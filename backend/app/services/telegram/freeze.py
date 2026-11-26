"""A frozen account (ADR-065): Telegram froze it for serious violations of its terms. It is read-only: most methods
answer FROZEN_METHOD_INVALID (420), and a peer it may not reach FROZEN_PARTICIPANT_MISSING (400). The app config
(help.getAppConfig) then has `freeze_since_date` (when it was frozen), `freeze_until_date` (when it will be DELETED
unless an appeal wins) and `freeze_appeal_url` (core.telegram.org/api/auth#frozen-accounts). What the config says
after a won appeal is not documented: zero / missing `freeze_since_date` is read as "not frozen" (VERIFY live).

How the service reacts (owner, 2026-11-26: "react at once, it must work perfectly"):
- the first freeze error of ANY request of the account (sends, joins, replies, dialogs, idle activity, the owner's
  tasks) marks it at once: paused, `last_error` FROZEN, its queued sends go to other accounts, a FROZEN event (an
  incident for the analytics, the health rating and the line before a block);
- then the app config is read ONCE for the dates and the appeal link: the incident moves to the moment Telegram froze
  it. A freeze is final until an appeal wins, so nothing is checked again by itself (owner: no wasted requests); the
  user's "Refresh" and @SpamBot check read the config again, and an unfrozen account then works again.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon.tl import types
from telethon.tl.functions.help import GetAppConfigRequest

from app.models import AccountEvent, TgAccount
from app.models.enums import AccountEventType, AccountStatus

log = logging.getLogger(__name__)

FROZEN = "FROZEN"  # TgAccount.last_error while the account is frozen
FREEZE_ERRORS = frozenset({"FrozenMethodInvalidError", "FrozenParticipantMissingError"})  # by name: any Telethon
HOLD = timedelta(days=3650)  # no deletion date given: the pause has no end (only an unfreeze lifts it)


def _now() -> datetime:
    return datetime.now(UTC)


# What the account was doing, by the refused request (for the incident's "during"): the analytics' words.
_DURING = (
    (("SendMessage", "SendMedia", "SendMultiMedia", "ForwardMessages"), "send"),
    (("JoinChannel", "ImportChatInvite", "CheckChatInvite", "JoinChatlist"), "join"),
    (("SendReaction", "ReadHistory", "GetMessagesViews", "ReadMessageContents"), "activity"),
    (("UpdateProfile", "UploadProfilePhoto", "UpdateUsername", "SetPrivacy"), "profile"),
    (("LeaveChannel", "DeleteChatUser", "LeaveChatlist"), "leave"),
)


def during_of(request: str) -> str:
    """ "SendMessageRequest" -> "send": what the account was doing when the freeze showed (other names as they are:
    "publish", "direct", "check", "connect")."""
    name = request.removesuffix("Request")
    return next((kind for names, kind in _DURING if name in names), "other" if request.endswith("Request") else request)


def is_freeze_error(exc: BaseException) -> bool:
    return type(exc).__name__ in FREEZE_ERRORS


def is_frozen(account: TgAccount) -> bool:
    return account.last_error == FROZEN and account.status not in (AccountStatus.DEAD, AccountStatus.DISCONNECTED)


@dataclass(frozen=True)
class FreezeInfo:
    since: datetime | None  # None: not frozen
    until: datetime | None  # deletion date unless appealed
    appeal_url: str | None

    @property
    def frozen(self) -> bool:
        return self.since is not None


def json_value(value: Any) -> Any:
    """Telegram's JSON (JSONValue) as plain Python."""
    if isinstance(value, types.JsonObject):
        return {item.key: json_value(item.value) for item in value.value}
    if isinstance(value, types.JsonArray):
        return [json_value(v) for v in value.value]
    if isinstance(value, (types.JsonString, types.JsonNumber, types.JsonBool)):
        return value.value
    return None


def _time(value: Any) -> datetime | None:
    try:
        seconds = int(value or 0)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(seconds, UTC) if seconds > 0 else None


def parse_config(config: dict[str, Any]) -> FreezeInfo:
    url = config.get("freeze_appeal_url")
    return FreezeInfo(
        since=_time(config.get("freeze_since_date")),
        until=_time(config.get("freeze_until_date")),
        appeal_url=str(url)[:255] if url else None,
    )


async def read(client: TelegramClient) -> FreezeInfo:
    """The freeze state from the account's app config (allowed for a frozen account, the docs say to ask it)."""
    result = await client(GetAppConfigRequest(hash=0))
    config = json_value(getattr(result, "config", None))
    return parse_config(config if isinstance(config, dict) else {})


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _hold_until(info: FreezeInfo | None, now: datetime) -> datetime:
    return info.until if info and info.until and info.until > now else now + HOLD


def mark(
    db: AsyncSession,
    account: TgAccount,
    *,
    during: str | None = None,
    code: str | None = None,
    info: FreezeInfo | None = None,
    now: datetime | None = None,
) -> bool:
    """Mark the account frozen (paused, FROZEN). True when it was not marked before (a new incident, a FROZEN event);
    the caller then hands its queued sends to other accounts. A switched-off or dead account is left as it is.
    Caller commits."""
    now = now or _now()
    if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        return False
    new = account.last_error != FROZEN
    account.status, account.last_error = AccountStatus.PAUSED, FROZEN
    if new or info is not None:  # another refused request of a marked account keeps the pause it has
        account.paused_until = _hold_until(info, now)
    if info is not None:
        account.frozen_since, account.frozen_until, account.freeze_appeal_url = info.since, info.until, info.appeal_url
        account.freeze_checked_at = now
    elif new:
        account.frozen_since = account.frozen_until = account.freeze_appeal_url = None
    if new:
        db.add(
            AccountEvent(
                account_id=account.id,
                type=AccountEventType.FROZEN,
                created_at=now,
                data={
                    "during": during_of(during) if during else None,
                    "code": code,
                    "since": _iso(info.since if info else None),
                    "until": _iso(info.until if info else None),
                    "appeal_url": info.appeal_url if info else None,
                },
            )  # fmt: skip
        )
        log.warning("Account %s is frozen by Telegram (%s during %s)", account.id, code, during)
    return new


async def _last_event(db: AsyncSession, account_id: int) -> AccountEvent | None:
    return await db.scalar(
        select(AccountEvent)
        .where(AccountEvent.account_id == account_id, AccountEvent.type == AccountEventType.FROZEN)
        .order_by(AccountEvent.id.desc())
        .limit(1)
    )


async def apply(db: AsyncSession, account: TgAccount, info: FreezeInfo, now: datetime | None = None) -> str:
    """What the app config says, applied: "new" (frozen, found by this look: the caller hands its sends over), "frozen"
    (still; the dates and the link are kept, the incident moves to the moment Telegram froze it), "unfrozen" (it works
    again: the caller releases its waiting sends) or "ok".
    Caller commits."""
    now = now or _now()
    if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        return "ok"
    account.freeze_checked_at = now
    if info.frozen:
        new = mark(db, account, during="check", code="APP_CONFIG", info=info, now=now)
        event = await _last_event(db, account.id)
        if event is not None and info.since and (event.data or {}).get("since") != _iso(info.since):
            event.data = {**(event.data or {}), "since": _iso(info.since), "until": _iso(info.until),
                          "appeal_url": info.appeal_url}  # fmt: skip
        return "new" if new else "frozen"
    if account.last_error != FROZEN:
        return "ok"
    db.add(
        AccountEvent(
            account_id=account.id,
            type=AccountEventType.STATUS_CHANGED,
            created_at=now,
            data={"old": account.status.value, "new": "active", "reason": "unfrozen"},
        )
    )
    account.status, account.paused_until, account.last_error = AccountStatus.ACTIVE, None, None
    account.frozen_since = account.frozen_until = account.freeze_appeal_url = None
    log.warning("Account %s is not frozen any more", account.id)
    return "unfrozen"
