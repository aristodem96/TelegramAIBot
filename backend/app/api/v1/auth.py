"""Login, registration and session endpoints. Public (no bearer) except change-password."""

import hashlib
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response
from sqlalchemy import select

from app.api.deps import CurrentUser, Db, get_email_codes, get_throttle
from app.api.errors import ApiError
from app.core.config import get_settings
from app.core.security import create_access_token
from app.models import User
from app.models.enums import UserStatus
from app.schemas.auth import (
    ChangePasswordRequest,
    Credentials,
    EmailCodeIn,
    EmailIn,
    GoogleConfigOut,
    GoogleLoginRequest,
    PasswordResetIn,
    RegisterRequest,
    TelegramConfigOut,
    TelegramLoginRequest,
    TokenResponse,
    VerificationSent,
)
from app.schemas.links import SourceIn
from app.schemas.users import UserOut
from app.services import auth, google_login, links, telegram_login
from app.services.auth import AuthError, Throttle
from app.services.events import audit
from app.services.mail import mailer
from app.services.mail.codes import EmailCodes, TooSoon
from app.services.mail.letters import letter

router = APIRouter(prefix="/auth", tags=["auth"])

COOKIE_NAME = "refresh_token"
COOKIE_PATH = "/api/v1/auth"  # the browser sends the refresh token only to these endpoints


def _set_cookie(response: Response, raw: str) -> None:
    settings = get_settings()
    response.set_cookie(
        COOKIE_NAME,
        raw,
        max_age=settings.refresh_token_days * 86400,
        path=COOKIE_PATH,
        httponly=True,
        secure=settings.app_env == "prod",
        samesite="lax",
    )


def _cookie_deletion_header() -> dict[str, str]:
    probe = Response()
    probe.delete_cookie(COOKIE_NAME, path=COOKIE_PATH, httponly=True, samesite="lax")
    return {"Set-Cookie": probe.headers["set-cookie"]}


async def _attribute(db: Db, request: Request, user: User, source: SourceIn | None) -> None:
    """Where the new user came from (ADR-046, ADR-054): the browser's last touch, else the tracked-link cookie."""
    await links.attribute(db, user, source, request.cookies.get(links.COOKIE))


def _client(request: Request) -> tuple[str | None, str | None]:
    """(user agent, IP). Behind a reverse proxy the real IP needs proxy headers (production setup, Phase 8)."""
    return request.headers.get("user-agent"), request.client.host if request.client else None


def _tokens(user: User) -> TokenResponse:
    return TokenResponse(
        access_token=create_access_token(user.id, user.role),
        expires_in=get_settings().access_token_minutes * 60,
        user=UserOut.model_validate(user),
    )


async def _start_session(db: Db, request: Request, response: Response, user: User, how: str) -> TokenResponse:
    agent, ip = _client(request)
    _set_cookie(response, await auth.issue_refresh(db, user, user_agent=agent, ip=ip))
    audit(db, user.id, f"auth.{how}", "user", user.id, ip=ip, agent=(agent or "")[:200] or None)
    await db.commit()
    return _tokens(user)


def _key(kind: str, value: str) -> str:
    return f"throttle:{kind}:{hashlib.sha256(value.lower().encode()).hexdigest()[:32]}"


Codes = Annotated[EmailCodes, Depends(get_email_codes)]
Thr = Annotated[Throttle, Depends(get_throttle)]
CODE_CHECKS_PER_IP = 30  # code / link checks an hour from one address (each code also allows only 5 tries)


async def _send_code(codes: EmailCodes, purpose: str, email: str, language: str, *, quiet: bool = False) -> None:
    """A letter with a new code and link (ADR-053). 429 `EMAIL_TOO_SOON` {seconds} within a minute of the last one,
    503 `EMAIL_SEND_FAILED` when the mail server refused; `quiet` swallows both (the caller answers the same anyway)."""
    try:
        issued = await codes.issue(purpose, email)
        subject, text, html = letter(purpose, language, email, issued.code, issued.token)
        await mailer.send_mail(email, subject, text, html)
    except TooSoon as exc:
        if not quiet:
            raise ApiError(
                429, "EMAIL_TOO_SOON", "Wait before asking for another letter", {"seconds": exc.seconds}
            ) from None
    except mailer.MailError:
        if not quiet:
            raise ApiError(503, "EMAIL_SEND_FAILED", "The letter could not be sent, try again later") from None


async def _check_code(codes: EmailCodes, throttle: Throttle, request: Request, purpose: str, body: EmailCodeIn) -> None:
    _, ip = _client(request)
    key = _key("email-code-ip", ip or "unknown")
    await throttle.check(key, CODE_CHECKS_PER_IP)
    await throttle.hit(key, 3600)
    result = await codes.check(purpose, auth.normalize_email(body.email), code=body.code, token=body.token)
    if result == "invalid":
        raise AuthError("The code is wrong", code="CODE_INVALID")
    if result != "ok":
        raise AuthError("The code has expired, ask for a new one", code="CODE_EXPIRED")


@router.post("/register", status_code=201)
async def register(
    body: RegisterRequest, request: Request, response: Response, db: Db, throttle: Thr, codes: Codes
) -> TokenResponse | VerificationSent:
    """With e-mail confirmation on (ADR-053) there is no session yet: a letter with a code goes out and the answer is
    `VerificationSent`; the session starts at `/auth/email/verify`. 422 `EMAIL_DISPOSABLE` for throwaway mailboxes."""
    _, ip = _client(request)
    ip_key = _key("register-ip", ip or "unknown")
    await throttle.check(ip_key, auth.REGISTER_ATTEMPTS)
    verify = mailer.verification_required()
    user = await auth.register(db, body.email, body.password, accept_terms=body.accept_terms, verify=verify)
    await throttle.hit(ip_key, auth.REGISTER_WINDOW)
    if not verify:
        await _attribute(db, request, user, body.source)
        return await _start_session(db, request, response, user, "register")
    await _attribute(db, request, user, body.source)
    audit(db, user.id, "auth.register_pending", "user", user.id, ip=ip)
    await db.commit()
    assert user.email
    try:
        await _send_code(codes, "verify", user.email, body.language)
    except ApiError as exc:
        if exc.code != "EMAIL_TOO_SOON":  # a repeated registration within a minute: the last code still works
            raise
    return VerificationSent(email=user.email)


@router.post("/email/verify")
async def auth_email_verify(
    body: EmailCodeIn, request: Request, response: Response, db: Db, throttle: Thr, codes: Codes
) -> TokenResponse:
    """The code from the letter (or the token of its link): the e-mail is confirmed, the trial and the session start.
    422 `CODE_INVALID` / `CODE_EXPIRED`, 409 `EMAIL_ALREADY_VERIFIED` (just log in)."""
    user = await db.scalar(select(User).where(User.email == auth.normalize_email(body.email)))
    if user is not None and user.email_verified_at is not None:
        raise AuthError("The e-mail is already confirmed", code="EMAIL_ALREADY_VERIFIED", kind="conflict")
    await _check_code(codes, throttle, request, "verify", body)
    if user is None:  # a code can only exist for a registered address; kept for safety
        raise AuthError("The code has expired, ask for a new one", code="CODE_EXPIRED")
    await auth.confirm_email(db, user)
    user.last_login_at = datetime.now(UTC)
    return await _start_session(db, request, response, user, "verify_email")


@router.post("/email/resend", status_code=204)
async def auth_email_resend(body: EmailIn, db: Db, codes: Codes) -> None:
    """A new letter for an address waiting for confirmation (the same answer for any other address).
    429 `EMAIL_TOO_SOON` {seconds}."""
    email = auth.normalize_email(body.email)
    user = await db.scalar(select(User).where(User.email == email))
    if user is not None and user.email_verified_at is None:
        await _send_code(codes, "verify", email, body.language)


def _can_reset(user: User) -> bool:
    return bool(user.password_hash or user.email_verified_at)


@router.post("/password/forgot", status_code=204)
async def auth_password_forgot(body: EmailIn, db: Db, codes: Codes) -> None:
    """A letter with a code for a new password. The answer is the same for any address (nobody learns who is
    registered); a letter goes out only to a user with a password or a confirmed e-mail (registered through Google:
    this is how they set a password, ADR-059)."""
    try:
        email = auth.normalize_email(body.email)
    except AuthError:
        return
    user = await db.scalar(select(User).where(User.email == email))
    if user is not None and _can_reset(user):
        await _send_code(codes, "reset", email, body.language, quiet=True)


@router.post("/password/reset")
async def auth_password_reset(
    body: PasswordResetIn, request: Request, response: Response, db: Db, throttle: Thr, codes: Codes
) -> TokenResponse:
    """A new password by the code from the letter: every other session ends, the e-mail counts as confirmed.
    422 `PASSWORD_LENGTH`, `CODE_INVALID`, `CODE_EXPIRED`."""
    auth.check_password_strength(body.password)
    await _check_code(codes, throttle, request, "reset", body)
    user = await db.scalar(select(User).where(User.email == auth.normalize_email(body.email)))
    if user is None or not _can_reset(user):
        raise AuthError("The code has expired, ask for a new one", code="CODE_EXPIRED")
    if user.status == UserStatus.BLOCKED:
        raise AuthError("The account is blocked", code="USER_BLOCKED", kind="forbidden")
    await auth.set_password(db, user, body.password)
    await auth.confirm_email(db, user)
    user.last_login_at = datetime.now(UTC)
    return await _start_session(db, request, response, user, "password_reset")


@router.post("/login")
async def login(
    body: Credentials, request: Request, response: Response, db: Db, throttle: Thr, codes: Codes
) -> TokenResponse:
    """403 `EMAIL_NOT_VERIFIED` {email} after a right password of an unconfirmed address: a new letter goes out."""
    _, ip = _client(request)
    keys = [
        (_key("login-email", body.email.strip()), auth.LOGIN_ATTEMPTS),
        (_key("login-ip", ip or "unknown"), auth.LOGIN_ATTEMPTS * 3),
    ]
    for key, limit in keys:
        await throttle.check(key, limit)
    try:
        user = await auth.authenticate(db, body.email, body.password)
    except AuthError as exc:
        if exc.code == "INVALID_CREDENTIALS":
            for key, _limit in keys:
                await throttle.hit(key, auth.LOGIN_WINDOW)
        raise
    await throttle.reset(keys[0][0])
    if user.email and user.email_verified_at is None and mailer.verification_required():
        email = user.email
        await db.rollback()  # the last login time is not a login yet
        await _send_code(codes, "verify", email, body.language, quiet=True)
        raise AuthError(
            "Confirm the e-mail first", code="EMAIL_NOT_VERIFIED", kind="forbidden", params={"email": email}
        )
    return await _start_session(db, request, response, user, "login")


@router.post("/refresh")
async def refresh(
    request: Request,
    response: Response,
    db: Db,
    refresh_token: Annotated[str | None, Cookie()] = None,
) -> TokenResponse:
    """A new access token for the refresh cookie; the cookie is replaced too (rotation)."""
    agent, ip = _client(request)
    try:
        user, raw = await auth.rotate_refresh(db, refresh_token, user_agent=agent, ip=ip)
    except AuthError as exc:
        raise ApiError(401, exc.code, str(exc), headers=_cookie_deletion_header()) from exc
    _set_cookie(response, raw)
    await db.commit()
    return _tokens(user)


@router.post("/logout", status_code=204)
async def logout(db: Db, response: Response, refresh_token: Annotated[str | None, Cookie()] = None) -> None:
    await auth.revoke_refresh(db, refresh_token)
    await db.commit()
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH, httponly=True, samesite="lax")


@router.post("/change-password")
async def change_password(
    body: ChangePasswordRequest, request: Request, response: Response, user: CurrentUser, db: Db
) -> TokenResponse:
    """Sets a new password, ends all other sessions and returns a fresh login for this one."""
    await auth.change_password(db, user, body.current_password, body.new_password)
    return await _start_session(db, request, response, user, "change_password")


@router.get("/telegram/config")
async def telegram_config() -> TelegramConfigOut:
    """Whether to show the "Log in with Telegram" button and for which bot."""
    on = telegram_login.enabled()
    return TelegramConfigOut(
        enabled=on,
        bot_username=get_settings().telegram_login_bot_username if on else None,
        bot_id=telegram_login.bot_id() if on else None,
    )


@router.post("/telegram")
async def telegram_login_endpoint(
    body: TelegramLoginRequest,
    request: Request,
    response: Response,
    db: Db,
    throttle: Annotated[Throttle, Depends(get_throttle)],
) -> TokenResponse:
    """Log in with the Telegram Login Widget's data. An unknown Telegram account registers (without e-mail and
    password) only with `accept_terms`; otherwise 404 `TELEGRAM_NOT_REGISTERED`."""
    _, ip = _client(request)
    key = _key("login-ip", ip or "unknown")
    await throttle.check(key, auth.LOGIN_ATTEMPTS * 3)
    try:
        user = await telegram_login.login_or_register(db, body.auth, accept_terms=body.accept_terms)
    except AuthError as exc:
        if exc.code in ("TELEGRAM_LOGIN_INVALID", "TELEGRAM_LOGIN_EXPIRED"):
            await throttle.hit(key, auth.LOGIN_WINDOW)
        raise
    await db.refresh(user, ["created_at"])  # filled by the database: not loaded after the flush
    if (datetime.now(UTC) - user.created_at).total_seconds() < 120:
        await _attribute(db, request, user, body.source)  # a Telegram account that has just registered
    return await _start_session(db, request, response, user, "telegram_login")


@router.post("/telegram/link")
async def telegram_link(body: TelegramLoginRequest, user: CurrentUser, db: Db) -> UserOut:
    """Link the Telegram account of the widget's data to the logged-in user."""
    await telegram_login.link(db, user, body.auth)
    await db.commit()
    return UserOut.model_validate(user)


@router.delete("/telegram/link")
async def telegram_unlink(user: CurrentUser, db: Db) -> UserOut:
    """Unlink Telegram; refused (409 `TELEGRAM_ONLY_LOGIN`) when the user has no e-mail and password to log in with."""
    await telegram_login.unlink(db, user)
    await db.commit()
    return UserOut.model_validate(user)


@router.get("/google/config")
async def google_config() -> GoogleConfigOut:
    """Whether to show the "Continue with Google" button (ADR-059) and with which OAuth client id."""
    on = google_login.enabled()
    return GoogleConfigOut(enabled=on, client_id=get_settings().google_client_id if on else None)


async def _google_identity(credential: str) -> google_login.GoogleIdentity:
    try:
        return await google_login.verify(credential)
    except AuthError as exc:
        if exc.code == "GOOGLE_UNAVAILABLE":
            raise ApiError(503, exc.code, str(exc)) from None
        raise


@router.post("/google")
async def google_login_endpoint(
    body: GoogleLoginRequest, request: Request, response: Response, db: Db, throttle: Thr
) -> TokenResponse:
    """Log in with the ID token of the Google button (ADR-059). A linked Google account logs in; one with the e-mail of
    an existing user is linked to them; an unknown one registers only with `accept_terms`, otherwise 404
    `GOOGLE_NOT_REGISTERED`. 422 `GOOGLE_EMAIL_NOT_VERIFIED` when Google has not confirmed the address."""
    _, ip = _client(request)
    key = _key("login-ip", ip or "unknown")
    await throttle.check(key, auth.LOGIN_ATTEMPTS * 3)
    try:
        who = await _google_identity(body.credential)
    except AuthError as exc:
        if exc.code in ("GOOGLE_LOGIN_INVALID", "GOOGLE_LOGIN_EXPIRED"):
            await throttle.hit(key, auth.LOGIN_WINDOW)
        raise
    user, created = await google_login.login_or_register(db, who, accept_terms=body.accept_terms)
    if created:
        await _attribute(db, request, user, body.source)
    return await _start_session(db, request, response, user, "google_login")


@router.post("/google/link")
async def google_link(body: GoogleLoginRequest, user: CurrentUser, db: Db) -> UserOut:
    """Link the Google account of the ID token to the logged-in user. 409 `GOOGLE_ALREADY_LINKED`."""
    await google_login.link(db, user, await _google_identity(body.credential))
    await db.commit()
    return UserOut.model_validate(user)


@router.delete("/google/link")
async def google_unlink(user: CurrentUser, db: Db) -> UserOut:
    """Unlink Google; refused (409 `GOOGLE_ONLY_LOGIN`) when the user would have no other way to log in."""
    await google_login.unlink(db, user)
    await db.commit()
    return UserOut.model_validate(user)
