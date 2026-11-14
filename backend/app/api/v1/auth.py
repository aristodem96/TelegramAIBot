"""Login, registration and session endpoints. Public (no bearer) except change-password."""

import hashlib
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response

from app.api.deps import CurrentUser, Db, get_throttle
from app.api.errors import ApiError
from app.core.config import get_settings
from app.core.security import create_access_token
from app.models import User
from app.schemas.auth import (
    ChangePasswordRequest,
    Credentials,
    RegisterRequest,
    TelegramConfigOut,
    TelegramLoginRequest,
    TokenResponse,
)
from app.schemas.users import UserOut
from app.services import auth, links, telegram_login
from app.services.auth import AuthError, Throttle
from app.services.events import audit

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


async def _attribute(db: Db, request: Request, user: User) -> None:
    """Remembers the tracked link the new user came through (the owner's ad statistics); no cookie, no mark."""
    code = request.cookies.get(links.COOKIE)
    if code and user.signup_link_id is None:
        link = await links.by_code(db, code[:16])
        if link is not None:
            user.signup_link_id = link.id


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


@router.post("/register", status_code=201)
async def register(
    body: RegisterRequest,
    request: Request,
    response: Response,
    db: Db,
    throttle: Annotated[Throttle, Depends(get_throttle)],
) -> TokenResponse:
    _, ip = _client(request)
    ip_key = _key("register-ip", ip or "unknown")
    await throttle.check(ip_key, auth.REGISTER_ATTEMPTS)
    user = await auth.register(db, body.email, body.password, accept_terms=body.accept_terms)
    await throttle.hit(ip_key, auth.REGISTER_WINDOW)
    await _attribute(db, request, user)
    return await _start_session(db, request, response, user, "register")


@router.post("/login")
async def login(
    body: Credentials,
    request: Request,
    response: Response,
    db: Db,
    throttle: Annotated[Throttle, Depends(get_throttle)],
) -> TokenResponse:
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
        await _attribute(db, request, user)  # a Telegram account that has just registered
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
