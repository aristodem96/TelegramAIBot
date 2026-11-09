from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.enums import JoinItemStatus, JoinTaskStatus
from app.schemas.common import ApiModel

LinkKindName = Literal["username", "invite", "chatlist"]


# ---- link previews ----


class PreviewRequest(BaseModel):
    account_id: int
    links: list[str] = Field(min_length=1, max_length=20, description="@name, t.me/…, t.me/+…, t.me/addlist/…")


class PreviewChatOut(BaseModel):
    tg_chat_id: int
    title: str
    is_member: bool  # the checking account is already in it


class PreviewItemOut(BaseModel):
    raw: str  # as typed
    link: str | None  # normalised; null when it could not be parsed
    kind: LinkKindName | None
    status: Literal["pending", "ok", "failed"]
    title: str | None
    members_count: int | None
    already: bool  # the checking account is already a member
    request_needed: bool  # an admin must approve the join request
    chats: list[PreviewChatOut]  # folders only
    error_code: str | None
    error_text: str | None


class PreviewOut(BaseModel):
    """Links are checked by the worker one by one; poll until `finished`. Expires 15 minutes after the request."""

    id: str
    account_id: int
    finished: bool
    items: list[PreviewItemOut]


# ---- join tasks ----


class TaskCreate(BaseModel):
    account_ids: list[int] = Field(min_length=1, max_length=500)
    links: list[str] = Field(min_length=1, max_length=50)
    chat_filter: list[int] | None = Field(
        default=None, max_length=2000, description="Folders: join only these chats (Telegram ids); null = all"
    )
    interval_seconds: int | None = Field(
        default=None, ge=0, le=86400, description="Pause between two joins of one account; null = service default"
    )


class TaskOut(ApiModel):
    id: int
    status: JoinTaskStatus
    links: list[str]  # catalog joins: entry titles instead of links (ADR-031)
    from_catalog: bool = False
    interval_seconds: int
    chat_filter_count: int | None  # chats chosen in folders; null = all
    created_at: datetime
    finished_at: datetime | None
    accounts_count: int
    total: int
    pending: int
    joined: int
    already: int
    requested: int
    failed: int
    skipped: int


class JoinItemOut(BaseModel):
    id: int
    account_id: int
    account_name: str
    link: str
    kind: str
    status: JoinItemStatus
    scheduled_at: datetime
    done_at: datetime | None
    title: str | None
    joined_count: int
    error_code: str | None
    error_text: str | None
    chats: list[str]  # titles of the chats joined through a folder
