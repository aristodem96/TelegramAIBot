"""Log in with Telegram (ADR-010, ADR-030): the Login Widget gives signed data about the Telegram user; the signature
is HMAC-SHA256 over the sorted `key=value` lines with the key SHA-256(bot token). A linked Telegram account logs in, a
new person may register through Telegram (accepting the terms), a logged-in user may link or unlink theirs. Callers
commit."""

import hashlib
import hmac
import time
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import User
from app.models.enums import UserStatus
from app.services.auth import AuthError
from app.services.billing.subscription import grant_trial
from app.services.errors import ServiceError


def enabled() -> bool:
    s = get_settings()
    return bool(s.telegram_login_bot_token and s.telegram_login_bot_username)


def bot_id() -> int | None:
    """The numeric id of the login bot: the part of its token before the colon (public, unlike the rest)."""
    token = get_settings().telegram_login_bot_token
    head = token.get_secret_value().partition(":")[0] if token else ""
    return int(head) if head.isdigit() else None


def _fail(message: str, code: str, kind: str = "unauthorized") -> AuthError:
    return AuthError(message, code=code, kind=kind)  # type: ignore[arg-type]


def verify(auth: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
    """The widget data when its signature is right and fresh; `AuthError` otherwise. Returns `id` (int), `username`."""
    settings = get_settings()
    if not enabled() or settings.telegram_login_bot_token is None:
        raise _fail("Login with Telegram is not set up", "TELEGRAM_LOGIN_DISABLED", "conflict")
    fields = {k: str(v) for k, v in auth.items() if k != "hash"}
    given = str(auth.get("hash", "")).lower()
    if not given or "id" not in fields or "auth_date" not in fields:
        raise _fail("The Telegram data is incomplete", "TELEGRAM_LOGIN_INVALID")
    check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    key = hashlib.sha256(settings.telegram_login_bot_token.get_secret_value().encode()).digest()
    expected = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, given):
        raise _fail("The Telegram signature is wrong", "TELEGRAM_LOGIN_INVALID")
    try:
        tg_id, issued = int(fields["id"]), int(fields["auth_date"])
    except ValueError:
        raise _fail("The Telegram data is incomplete", "TELEGRAM_LOGIN_INVALID") from None
    if (now or time.time()) - issued > settings.telegram_login_max_age_seconds:
        raise _fail("The Telegram login is too old, try again", "TELEGRAM_LOGIN_EXPIRED")
    return {"id": tg_id, "username": (auth.get("username") or None) and str(auth["username"])[:64]}


async def _by_telegram(db: AsyncSession, tg_id: int) -> User | None:
    return await db.scalar(select(User).where(User.tg_user_id == tg_id))


async def login_or_register(
    db: AsyncSession, auth: dict[str, Any], *, accept_terms: bool, now: float | None = None
) -> User:
    """A linked Telegram account logs in; an unknown one registers if the terms are accepted (no e-mail or password)."""
    who = verify(auth, now=now)
    user = await _by_telegram(db, who["id"])
    stamp = datetime.now(UTC)
    if user is None:
        if not accept_terms:
            raise _fail("This Telegram account is not registered", "TELEGRAM_NOT_REGISTERED", "not_found")
        user = User(tg_user_id=who["id"], username=who["username"], terms_accepted_at=stamp, last_login_at=stamp)
        db.add(user)
        await db.flush()
        await grant_trial(db, user.id, stamp)  # once per user (ADR-026)
        return user
    if user.status == UserStatus.BLOCKED:
        raise _fail("The account is blocked", "USER_BLOCKED", "forbidden")
    if who["username"] and user.username != who["username"] and not user.email:
        user.username = who["username"]
    user.last_login_at = stamp
    return user


class TelegramLinkError(ServiceError):
    kind = "conflict"


async def link(db: AsyncSession, user: User, auth: dict[str, Any], *, now: float | None = None) -> None:
    who = verify(auth, now=now)
    other = await _by_telegram(db, who["id"])
    if other is not None and other.id != user.id:
        raise TelegramLinkError("This Telegram account is linked to another user", code="TELEGRAM_ALREADY_LINKED")
    if user.tg_user_id is not None and user.tg_user_id != who["id"]:
        raise TelegramLinkError("Another Telegram account is linked: unlink it first", code="TELEGRAM_ALREADY_LINKED")
    user.tg_user_id = who["id"]
    if who["username"] and not user.username:
        user.username = who["username"]


async def unlink(db: AsyncSession, user: User) -> None:
    """Unlinking is refused when it would leave no way to log in."""
    if user.tg_user_id is None:
        return
    if not (user.email and user.password_hash) and user.google_sub is None:
        raise TelegramLinkError("Set an e-mail and a password before unlinking Telegram", code="TELEGRAM_ONLY_LOGIN")
    user.tg_user_id = None
