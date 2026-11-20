from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import UserRole
from app.schemas.common import ApiModel


class UserOut(ApiModel):
    id: int
    email: str | None
    username: str | None
    telegram_linked: bool  # a Telegram account is linked: "Log in with Telegram" works
    google_linked: bool  # a Google account is linked: "Continue with Google" works (ADR-059)
    email_login: bool  # false for a user who registered through Telegram: Telegram is their only way in
    role: UserRole
    timezone: str
    auto_leave_forbidden_chats: bool
    terms_accepted_at: datetime | None
    last_login_at: datetime | None
    created_at: datetime


class UserUpdate(BaseModel):
    """Settings the user changes themselves; only the fields that are sent change."""

    auto_leave_forbidden_chats: bool | None = None  # ADR-021: leave groups where writing is forbidden
    timezone: str | None = Field(
        default=None, min_length=1, max_length=64, description="IANA name, e.g. Europe/Kyiv; the default for schedules"
    )
