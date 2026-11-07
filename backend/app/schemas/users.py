from datetime import datetime

from pydantic import BaseModel

from app.models.enums import UserRole
from app.schemas.common import ApiModel


class UserOut(ApiModel):
    id: int
    email: str | None
    username: str | None
    role: UserRole
    timezone: str
    auto_leave_forbidden_chats: bool
    terms_accepted_at: datetime | None
    last_login_at: datetime | None
    created_at: datetime


class UserUpdate(BaseModel):
    """Settings the user changes themselves; only the fields that are sent change."""

    auto_leave_forbidden_chats: bool | None = None  # ADR-021: leave groups where writing is forbidden
