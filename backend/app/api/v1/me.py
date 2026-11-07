from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter

from app.api.deps import CurrentUser, Db
from app.api.errors import ApiError
from app.schemas.users import UserOut, UserUpdate

router = APIRouter(tags=["me"])


@router.get("/me")
async def get_me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


@router.patch("/me")
async def update_me(body: UserUpdate, user: CurrentUser, db: Db) -> UserOut:
    """Own settings; only the sent fields change. Auto-leave makes the worker leave a group after repeated "write
    forbidden" errors. The time zone is what new campaigns and interaction groups start with."""
    if body.timezone is not None:
        zone = body.timezone.strip()
        try:
            ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
            raise ApiError(422, "INVALID_TIMEZONE", "Unknown time zone", {"timezone": zone}) from exc
        user.timezone = zone
    if body.auto_leave_forbidden_chats is not None:
        user.auto_leave_forbidden_chats = body.auto_leave_forbidden_chats
    await db.commit()
    return UserOut.model_validate(user)
