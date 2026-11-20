"""Log in with Google (ADR-059): the Google Identity Services button gives the browser an ID token (a JWT signed by
Google, RS256). The server checks the signature with Google's public keys, the audience (our client id), the issuer
and the expiry; nothing else the browser says is trusted. A linked Google account logs in; an unknown one with the
e-mail of an existing user is linked to that user (Google has confirmed the address); a new person registers
(accepting the terms). A logged-in user may link or unlink theirs. Callers commit."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import User
from app.models.enums import UserStatus
from app.services.auth import AuthError, confirm_email, normalize_email, revoke_all
from app.services.billing.subscription import grant_trial
from app.services.errors import ServiceError

CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("accounts.google.com", "https://accounts.google.com")
LEEWAY = 60  # seconds of clock difference with Google


def enabled() -> bool:
    return bool(get_settings().google_client_id)


def _fail(message: str, code: str, kind: str = "unauthorized") -> AuthError:
    return AuthError(message, code=code, kind=kind)  # type: ignore[arg-type]


@lru_cache(maxsize=1)
def _keys() -> jwt.PyJWKClient:
    # Google rotates its keys every few days and serves them with a long cache lifetime.
    return jwt.PyJWKClient(CERTS_URL, cache_jwk_set=True, lifespan=3600, timeout=10)


def _signing_key(token: str) -> Any:
    """The public key the token is signed with (a blocking HTTP request the first time an hour)."""
    return _keys().get_signing_key_from_jwt(token).key


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str  # Google's stable account id
    email: str | None  # normalized; None when Google has not confirmed it
    name: str | None


async def verify(credential: str) -> GoogleIdentity:
    """The identity in a valid ID token; `AuthError` otherwise."""
    client_id = get_settings().google_client_id
    if not client_id:
        raise _fail("Login with Google is not set up", "GOOGLE_LOGIN_DISABLED", "conflict")
    try:
        key = await asyncio.to_thread(_signing_key, credential)
        claims = jwt.decode(
            credential,
            key,
            algorithms=["RS256"],
            audience=client_id,
            leeway=LEEWAY,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.ExpiredSignatureError:
        raise _fail("The Google login is too old, try again", "GOOGLE_LOGIN_EXPIRED") from None
    except jwt.PyJWKClientConnectionError:  # the API answers 503
        raise _fail("Google could not be reached, try again later", "GOOGLE_UNAVAILABLE", "conflict") from None
    except jwt.PyJWTError:
        raise _fail("The Google sign-in is not valid", "GOOGLE_LOGIN_INVALID") from None
    if claims.get("iss") not in ISSUERS or not str(claims.get("sub") or ""):
        raise _fail("The Google sign-in is not valid", "GOOGLE_LOGIN_INVALID")
    email: str | None = None
    if claims.get("email") and claims.get("email_verified") in (True, "true"):
        try:
            email = normalize_email(str(claims["email"]))
        except AuthError:
            email = None
    name = str(claims["name"])[:64] if claims.get("name") else None
    return GoogleIdentity(sub=str(claims["sub"])[:255], email=email, name=name)


async def _by_sub(db: AsyncSession, sub: str) -> User | None:
    return await db.scalar(select(User).where(User.google_sub == sub))


async def _by_email(db: AsyncSession, email: str | None) -> User | None:
    return await db.scalar(select(User).where(User.email == email)) if email else None


async def _attach_to(db: AsyncSession, user: User, who: GoogleIdentity) -> None:
    """Link Google to a user with the same e-mail. A registration nobody confirmed with the code is confirmed now, and
    its password dropped: whoever typed it has not proved the address is theirs (ADR-053, ADR-059)."""
    user.google_sub = who.sub
    if user.email_verified_at is None:
        if user.password_hash:
            user.password_hash = None
            await revoke_all(db, user.id)
        await confirm_email(db, user)


async def login_or_register(db: AsyncSession, who: GoogleIdentity, *, accept_terms: bool) -> tuple[User, bool]:
    """(the user, whether they have just registered)."""
    stamp = datetime.now(UTC)
    user = await _by_sub(db, who.sub)
    if user is None:
        user = await _by_email(db, who.email)
        if user is not None:
            if user.google_sub is not None:  # the address belongs to a user linked to another Google account
                raise _fail("This e-mail is linked to another Google account", "GOOGLE_ALREADY_LINKED", "conflict")
            if user.status != UserStatus.BLOCKED:
                await _attach_to(db, user, who)
    if user is None:
        if not who.email:
            raise _fail("Google did not confirm the e-mail of this account", "GOOGLE_EMAIL_NOT_VERIFIED", "invalid")
        if not accept_terms:
            raise _fail("This Google account is not registered", "GOOGLE_NOT_REGISTERED", "not_found")
        user = User(
            email=who.email, google_sub=who.sub, terms_accepted_at=stamp, last_login_at=stamp, email_verified_at=stamp
        )
        db.add(user)
        await db.flush()
        await grant_trial(db, user.id, stamp)  # once per user (ADR-026)
        return user, True
    if user.status == UserStatus.BLOCKED:
        raise _fail("The account is blocked", "USER_BLOCKED", "forbidden")
    user.last_login_at = stamp
    return user, False


class GoogleLinkError(ServiceError):
    kind = "conflict"


async def link(db: AsyncSession, user: User, who: GoogleIdentity) -> None:
    """Link the Google account to the logged-in user. A user without an e-mail (registered through Telegram) gets the
    Google one, confirmed, when no one else has it."""
    other = await _by_sub(db, who.sub)
    if other is not None and other.id != user.id:
        raise GoogleLinkError("This Google account is linked to another user", code="GOOGLE_ALREADY_LINKED")
    if user.google_sub is not None and user.google_sub != who.sub:
        raise GoogleLinkError("Another Google account is linked: unlink it first", code="GOOGLE_ALREADY_LINKED")
    user.google_sub = who.sub
    if user.email is None and who.email and await _by_email(db, who.email) is None:
        user.email = who.email
        user.email_verified_at = datetime.now(UTC)


async def unlink(db: AsyncSession, user: User) -> None:
    """Unlinking is refused when it would leave no way to log in."""
    if user.google_sub is None:
        return
    if not user.password_hash and user.tg_user_id is None:
        raise GoogleLinkError("Set a password or link Telegram before unlinking Google", code="GOOGLE_ONLY_LOGIN")
    user.google_sub = None
