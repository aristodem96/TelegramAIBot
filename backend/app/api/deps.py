"""Dependencies shared by all routers: DB session, current user, role guard, ownership, pagination."""

from collections.abc import Callable, Coroutine
from functools import lru_cache
from typing import Annotated, Any

from fastapi import Depends, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import ApiError, NotFound
from app.core.config import get_settings
from app.core.security import TokenError, decode_access_token
from app.db.session import get_db
from app.models import User
from app.models.enums import UserRole, UserStatus
from app.services.auth import Throttle
from app.services.job_results import ResultStore
from app.services.mail.codes import EmailCodes
from app.services.telegram.join_preview import PreviewStore
from app.services.telegram.login_store import LoginStore

_bearer = HTTPBearer(auto_error=False, description="Access token (JWT) of the logged-in user")

Db = Annotated[AsyncSession, Depends(get_db)]


def _unauthorized(code: str, message: str) -> ApiError:
    return ApiError(401, code, message, headers={"WWW-Authenticate": "Bearer"})


async def get_current_user(
    db: Db, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> User:
    """The user from the access token. Every API call works inside this user's data (`user_id`)."""
    if credentials is None:
        raise _unauthorized("UNAUTHORIZED", "Authentication required")
    try:
        claims = decode_access_token(credentials.credentials)
    except TokenError as exc:
        if exc.expired:
            raise _unauthorized("TOKEN_EXPIRED", "Access token expired") from exc
        raise _unauthorized("TOKEN_INVALID", "Invalid access token") from exc
    user = await db.get(User, claims.user_id)
    if user is None:
        raise _unauthorized("TOKEN_INVALID", "Invalid access token")
    if user.status == UserStatus.BLOCKED:
        raise ApiError(403, "USER_BLOCKED", "The account is blocked")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_optional_user(
    db: Db, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> User | None:
    """The user when a token is sent (an expired one is still a 401, so the panel refreshes it), else `None`."""
    return None if credentials is None else await get_current_user(db, credentials)


OptionalUser = Annotated[User | None, Depends(get_optional_user)]


def require_roles(*roles: UserRole) -> Callable[[User], Coroutine[Any, Any, User]]:
    """Dependency factory for admin-only endpoints (Phase 7): `Depends(require_roles(UserRole.ADMIN))`."""

    async def check(user: CurrentUser) -> User:
        if user.role not in roles:
            raise ApiError(403, "FORBIDDEN", "Not enough rights")
        return user

    return check


Admin = Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.OWNER))]
Owner = Annotated[User, Depends(require_roles(UserRole.OWNER))]


def client_ip(request: Request) -> str | None:
    """The caller's IP for the audit log. Behind a reverse proxy it needs the proxy headers (Phase 8)."""
    return request.client.host if request.client else None


async def get_owned_or_404[M](db: AsyncSession, model: type[M], object_id: int, user_id: int) -> M:
    """Load an object that has a `user_id` column; someone else's object is the same 404 as a missing one.
    Objects without their own `user_id` (chats, events ...) are reached through their owner (account, campaign)."""
    obj = await db.get(model, object_id)
    if obj is None or getattr(obj, "user_id", None) != user_id:
        raise NotFound(model.__name__)
    return obj


class PageParams:
    def __init__(
        self,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> None:
        self.limit = limit
        self.offset = offset


Paging = Annotated[PageParams, Depends()]


@lru_cache
def _redis() -> Redis:
    return Redis.from_url(get_settings().redis_url)


def get_redis() -> Redis:
    """The shared Redis connection (queue length, worker health in the admin statistics)."""
    return _redis()


RedisDep = Annotated[Redis, Depends(get_redis)]


def get_throttle() -> Throttle:
    return Throttle(_redis())


def get_login_store() -> LoginStore:
    return LoginStore(_redis())


def get_preview_store() -> PreviewStore:
    return PreviewStore(_redis())


def get_result_store() -> ResultStore:
    return ResultStore(_redis())


def get_email_codes() -> EmailCodes:
    return EmailCodes(_redis())
