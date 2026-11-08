"""Access to an account (ADR-034): the service messages of Telegram (login codes) and the active sessions.

Runs in the worker with the pool's connection: the API never connects to Telegram itself (one connection per
account)."""

import re
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient, utils
from telethon import errors as tg_errors
from telethon.tl.functions.account import GetAuthorizationsRequest, ResetAuthorizationRequest
from telethon.tl.types import PeerUser

from app.models import TgAccount
from app.models.enums import AccountEventType
from app.services.events import account_event, audit
from app.services.telegram.country import country_code

TELEGRAM_SERVICE_ID = 777000  # the "Telegram" account that sends login codes and notifications
CODE_RE = re.compile(r"(?<!\d)(\d{5,6})(?!\d)")  # login codes are 5-6 digits; the first one in the text
DIALOGS_TO_SEARCH = 200  # where to look for the Telegram chat when the session has not met it yet


class AccessError(Exception):
    """A refused action with a code for the panel."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class ServiceMessage:
    message_id: int
    date: datetime
    text: str
    code: str | None  # the login code found in the text


@dataclass(frozen=True)
class SessionInfo:
    hash: int
    current: bool  # the session of this service
    device: str
    platform: str
    system: str
    app: str
    created: datetime | None
    active: datetime | None
    place: str | None  # "City, Country" as Telegram writes it
    country_code: str | None
    ip: str | None  # hidden for our own session: it is the address of the proxy (a secret)


def find_code(text: str | None) -> str | None:
    match = CODE_RE.search(text or "")
    return match.group(1) if match else None


async def _telegram_peer(client: TelegramClient):
    """The chat with Telegram (777000): from the session cache, else from the dialogs."""
    try:
        return await client.get_input_entity(PeerUser(TELEGRAM_SERVICE_ID))
    except (ValueError, TypeError):
        pass
    async for dialog in client.iter_dialogs(limit=DIALOGS_TO_SEARCH):
        if utils.get_peer_id(dialog.entity) == TELEGRAM_SERVICE_ID:
            return dialog.input_entity
    return None


async def telegram_messages(client: TelegramClient, limit: int = 5) -> list[ServiceMessage]:
    """The latest messages from Telegram itself, newest first. Read only: they are not marked as read."""
    peer = await _telegram_peer(client)
    if peer is None:
        return []
    messages = await client.get_messages(peer, limit=limit)
    return [
        ServiceMessage(message_id=m.id, date=m.date, text=m.message or "", code=find_code(m.message))
        for m in messages
        if m is not None and (m.message or "").strip()
    ]


async def list_sessions(client: TelegramClient) -> list[SessionInfo]:
    """Every logged-in session of the account, ours first, then the most recently active."""
    result = await client(GetAuthorizationsRequest())
    sessions = [
        SessionInfo(
            hash=a.hash,
            current=bool(a.current),
            device=a.device_model or "",
            platform=a.platform or "",
            system=a.system_version or "",
            app=" ".join(part for part in (a.app_name, a.app_version) if part),
            created=a.date_created,
            active=a.date_active,
            place=(a.country or "").strip() or None,
            country_code=country_code(a.country),
            ip=None if a.current else (a.ip or None),
        )
        for a in result.authorizations
    ]
    sessions.sort(key=lambda s: (not s.current, -(s.active.timestamp() if s.active else 0)))
    return sessions


async def reset_session(client: TelegramClient, session_hash: int) -> None:
    """Ends another session of the account. Our own one cannot be ended here."""
    sessions = await list_sessions(client)
    target = next((s for s in sessions if s.hash == session_hash), None)
    if target is None:
        raise AccessError("SESSION_NOT_FOUND", "The session has already ended")
    if target.current:
        raise AccessError("SESSION_IS_CURRENT", "The session of the service cannot be ended")
    try:
        await client(ResetAuthorizationRequest(hash=session_hash))
    except tg_errors.RPCError as exc:
        if isinstance(exc, tg_errors.FreshResetAuthorisationForbiddenError) or "FRESH_RESET" in str(exc).upper():
            # Telegram: a session younger than 24 hours cannot end others.
            raise AccessError("SESSION_TOO_FRESH", "The session of the service is less than 24 hours old") from exc
        if isinstance(exc, tg_errors.HashInvalidError):
            raise AccessError("SESSION_NOT_FOUND", "The session has already ended") from exc
        raise


def _session_dict(s: SessionInfo) -> dict:
    return {
        "hash": str(s.hash),
        "current": s.current,
        "device": s.device,
        "platform": s.platform,
        "system": s.system,
        "app": s.app,
        "created": s.created.isoformat() if s.created else None,
        "active": s.active.isoformat() if s.active else None,
        "place": s.place,
        "country_code": s.country_code,
        "ip": s.ip,
    }


async def run_access(db: AsyncSession, client: TelegramClient, account: TgAccount, kind: str, data: dict) -> dict:
    """One access job of the panel (`tg_codes` / `tg_sessions` / `tg_session_reset`); returns the result fields."""
    if kind == "tg_codes":
        messages = await telegram_messages(client)
        return {
            "items": [
                {"message_id": m.message_id, "date": m.date.isoformat(), "text": m.text, "code": m.code}
                for m in messages
            ]
        }
    if kind == "tg_sessions":
        return {"items": [_session_dict(s) for s in await list_sessions(client)]}
    if kind == "tg_session_reset":
        session_hash = int(data["hash"])
        target = next((s for s in await list_sessions(client) if s.hash == session_hash), None)
        await reset_session(client, session_hash)
        details = {"device": target.device, "app": target.app, "place": target.place} if target else {}
        account_event(db, account.id, AccountEventType.SESSION_RESET, by_user_id=data["user_id"], **details)
        audit(db, data["user_id"], "account.session_reset", "tg_account", account.id, ip=data.get("ip"),
              account_user_id=account.user_id, **details)  # fmt: skip
        return {}
    raise ValueError(f"unknown access kind {kind}")
