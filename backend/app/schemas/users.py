from datetime import datetime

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
