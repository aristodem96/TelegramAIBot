"""Panel accounts: registration, login, refresh tokens (rotation with theft detection), password change.

The access token (JWT, short) is issued by `core/security.py`; the refresh token is a random string kept in an httpOnly
cookie, only its SHA-256 is stored (`RefreshToken`). Callers commit.
"""

import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import hash_password, verify_password
from app.models import RefreshToken, User
from app.models.enums import UserStatus
from app.services.billing.subscription import grant_trial
from app.services.errors import ServiceError
from app.services.mail.disposable import is_disposable

PASSWORD_MIN, PASSWORD_MAX = 8, 128
EMAIL_MAX = 255
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# A token rotated a moment ago may be presented again by a second tab that has not seen the new cookie yet:
# that is a race, not theft.
REUSE_GRACE = timedelta(seconds=10)

LOGIN_ATTEMPTS, LOGIN_WINDOW = 10, 15 * 60  # failed logins per e-mail / per IP (x3) in the window, seconds
REGISTER_ATTEMPTS, REGISTER_WINDOW = 10, 60 * 60  # registrations per IP in the window

# Verified when the e-mail is unknown, so the answer takes as long as for a known one.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


class AuthError(ServiceError):
    code = "AUTH_ERROR"


class Counter(Protocol):
    """The part of Redis the throttle uses."""

    async def incr(self, key: str) -> int: ...
    async def expire(self, key: str, seconds: int) -> bool | int: ...
    async def get(self, key: str) -> bytes | str | None: ...
    async def delete(self, *keys: str) -> int: ...


class Throttle:
    """Counts failures per key in a time window; `check` refuses once the limit is reached."""

    def __init__(self, counter: Counter) -> None:
        self._c = counter

    async def check(self, key: str, limit: int) -> None:
        value = await self._c.get(key)
        if value is not None and int(value) >= limit:
            raise AuthError("Too many attempts, try again later", code="TOO_MANY_ATTEMPTS", kind="rate_limited")

    async def reached(self, key: str, limit: int) -> bool:
        """`check` without the error: true once the limit is reached."""
        value = await self._c.get(key)
        return value is not None and int(value) >= limit

    async def hit(self, key: str, window: int) -> None:
        if await self._c.incr(key) == 1:
            await self._c.expire(key, window)

    async def reset(self, key: str) -> None:
        await self._c.delete(key)


def _now() -> datetime:
    return datetime.now(UTC)


def normalize_email(email: str) -> str:
    value = email.strip().lower()
    if len(value) > EMAIL_MAX or not _EMAIL.match(value):
        raise AuthError("Invalid e-mail address", code="INVALID_EMAIL")
    return value


def check_password_strength(password: str) -> None:
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        raise AuthError(
            "Password length is not allowed",
            code="PASSWORD_LENGTH",
            params={"min": PASSWORD_MIN, "max": PASSWORD_MAX},
        )


def _digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _invalid_credentials() -> AuthError:
    return AuthError("Wrong e-mail or password", code="INVALID_CREDENTIALS", kind="unauthorized")


# ---- accounts ----


async def register(db: AsyncSession, email: str, password: str, *, accept_terms: bool, verify: bool = False) -> User:
    """A new user. With `verify` (ADR-053) the e-mail is not confirmed yet: no trial until it is, and an address that
    nobody confirmed can be registered again (the password is replaced), so no one can hold someone else's e-mail."""
    email = normalize_email(email)
    if is_disposable(email):
        raise AuthError("Throwaway mailboxes are not accepted", code="EMAIL_DISPOSABLE")
    check_password_strength(password)
    if not accept_terms:
        raise AuthError("The terms must be accepted", code="TERMS_NOT_ACCEPTED")
    now = _now()
    existing = await db.scalar(select(User).where(User.email == email))
    if existing is not None:
        if verify and existing.email_verified_at is None and existing.password_hash:
            existing.password_hash, existing.terms_accepted_at = hash_password(password), now
            return existing
        raise AuthError("This e-mail is already registered", code="EMAIL_TAKEN", kind="conflict")
    user = User(
        email=email,
        password_hash=hash_password(password),
        terms_accepted_at=now,
        last_login_at=now,
        email_verified_at=None if verify else now,
    )
    db.add(user)
    await db.flush()
    if not verify:
        await grant_trial(db, user.id, now)  # once per user (ADR-026)
    return user


async def confirm_email(db: AsyncSession, user: User) -> None:
    """The code from the letter was right: the e-mail is confirmed and the trial starts (once per user)."""
    if user.email_verified_at is None:
        user.email_verified_at = _now()
        await grant_trial(db, user.id, user.email_verified_at)


async def set_password(db: AsyncSession, user: User, new: str) -> None:
    """Password reset by a code from the letter (ADR-053): every login session ends."""
    check_password_strength(new)
    user.password_hash = hash_password(new)
    await revoke_all(db, user.id)


async def authenticate(db: AsyncSession, email: str, password: str) -> User:
    """The user for the credentials. Wrong e-mail, wrong password and a user without a password look the same."""
    try:
        email = normalize_email(email)
    except AuthError:
        raise _invalid_credentials() from None
    user = await db.scalar(select(User).where(User.email == email))
    stored = user.password_hash if user and user.password_hash else _DUMMY_HASH
    ok = verify_password(stored, password)
    if user is None or not user.password_hash or not ok:
        raise _invalid_credentials()
    if user.status == UserStatus.BLOCKED:
        raise AuthError("The account is blocked", code="USER_BLOCKED", kind="forbidden")
    user.last_login_at = _now()
    return user


async def change_password(db: AsyncSession, user: User, current: str, new: str) -> None:
    """Set a new password and end every login session (the caller starts a fresh one)."""
    if not user.password_hash or not verify_password(user.password_hash, current):
        raise AuthError("The current password is wrong", code="WRONG_PASSWORD")
    check_password_strength(new)
    user.password_hash = hash_password(new)
    await revoke_all(db, user.id)


# ---- refresh tokens ----


async def issue_refresh(
    db: AsyncSession,
    user: User,
    *,
    family_id: str | None = None,
    user_agent: str | None = None,
    ip: str | None = None,
) -> str:
    """A new refresh token (raw value for the cookie). `family_id` continues an existing login on rotation."""
    raw = secrets.token_urlsafe(48)
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=_digest(raw),
            family_id=family_id or secrets.token_hex(16),
            expires_at=_now() + timedelta(days=get_settings().refresh_token_days),
            user_agent=(user_agent or "")[:255] or None,
            ip=ip,
        )
    )
    await db.flush()
    return raw


async def _revoke_family(db: AsyncSession, family_id: str) -> None:
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=_now())
    )


def _refresh_invalid() -> AuthError:
    return AuthError("Session expired, log in again", code="REFRESH_INVALID", kind="unauthorized")


async def rotate_refresh(
    db: AsyncSession, raw: str | None, *, user_agent: str | None = None, ip: str | None = None
) -> tuple[User, str]:
    """Exchange a valid refresh token for a new one. A token that was already used outside the grace period means it
    leaked: the whole login (family) is revoked — that is committed here, because the caller fails right after.
    Returns the user and the new raw token."""
    if not raw:
        raise _refresh_invalid()
    row = await db.scalar(select(RefreshToken).where(RefreshToken.token_hash == _digest(raw)).with_for_update())
    now = _now()
    if row is None:
        raise _refresh_invalid()
    if row.revoked_at is not None:
        if now - row.revoked_at > REUSE_GRACE:
            await _revoke_family(db, row.family_id)
            await db.commit()
        raise _refresh_invalid()
    if row.expires_at <= now:
        raise _refresh_invalid()
    user = await db.get(User, row.user_id)
    if user is None or user.status == UserStatus.BLOCKED:
        raise _refresh_invalid()
    row.revoked_at = now
    new = await issue_refresh(db, user, family_id=row.family_id, user_agent=user_agent, ip=ip)
    return user, new


async def revoke_refresh(db: AsyncSession, raw: str | None) -> None:
    """Log out: end the login the token belongs to (an unknown token is ignored)."""
    if not raw:
        return
    row = await db.scalar(select(RefreshToken).where(RefreshToken.token_hash == _digest(raw)))
    if row is not None:
        await _revoke_family(db, row.family_id)


async def revoke_all(db: AsyncSession, user_id: int) -> None:
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=_now())
    )
