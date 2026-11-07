from fastapi import APIRouter

from app.api.deps import CurrentUser, Db
from app.schemas.users import UserOut, UserUpdate

router = APIRouter(tags=["me"])


@router.get("/me")
async def get_me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


@router.patch("/me")
async def update_me(body: UserUpdate, user: CurrentUser, db: Db) -> UserOut:
    """Own settings. Auto-leave makes the worker leave a group after repeated "write forbidden" errors."""
    if body.auto_leave_forbidden_chats is not None:
        user.auto_leave_forbidden_chats = body.auto_leave_forbidden_chats
    await db.commit()
    return UserOut.model_validate(user)
