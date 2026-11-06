from fastapi import APIRouter

from app.api.deps import CurrentUser
from app.schemas.users import UserOut

router = APIRouter(tags=["me"])


@router.get("/me")
async def get_me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)
