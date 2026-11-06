"""Login, registration and session endpoints. Public (no bearer) except change-password."""

import hashlib
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response

from app.api.deps import CurrentUser, Db, get_throttle
from app.api.errors import ApiError
from app.core.config import get_settings
from app.core.security import create_access_token
from app.models import User
from app.schemas.auth import ChangePasswordRequest, Credentials, RegisterRequest, TokenResponse
from app.schemas.users import UserOut
from app.services import auth
from app.services.auth import AuthError, Throttle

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


def _client(request: Request) -> tuple[str | None, str | None]:
    """(user agent, IP). Behind a reverse proxy the real IP needs proxy headers (production setup, Phase 8)."""
    return request.headers.get("user-agent"), request.client.host if request.client else None


def _tokens(user: User) -> TokenResponse:
    return TokenResponse(
        access_token=create_access_token(user.id, user.role),
        expires_in=get_settings().access_token_minutes * 60,
        user=UserOut.model_validate(user),
    )


async def _start_session(db: Db, request: Request, response: Response, user: User) -> TokenResponse:
    agent, ip = _client(request)
    _set_cookie(response, await auth.issue_refresh(db, user, user_agent=agent, ip=ip))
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
    return await _start_session(db, request, response, user)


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
    return await _start_session(db, request, response, user)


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
    return await _start_session(db, request, response, user)
