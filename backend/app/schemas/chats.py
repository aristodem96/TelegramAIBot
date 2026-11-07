from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.models.enums import ChatType
from app.schemas.common import ApiModel


class FolderRef(BaseModel):
    id: int
    title: str


class FolderOut(ApiModel):
    """A Telegram folder of an account; `chats_count` = its chats the service knows (synced)."""

    id: int
    account_id: int
    title: str
    emoticon: str | None
    is_chatlist: bool  # added by an addlist link
    chats_count: int
    synced_at: datetime | None


class ChatLinkOut(BaseModel):
    """One chat as one account sees it: membership, rights, sending-pool state and error streaks."""

    account_id: int
    account_name: str
    chat_id: int  # internal id (not the Telegram one)
    tg_chat_id: int
    type: ChatType
    title: str
    username: str | None
    members_count: int | None
    slowmode_seconds: int
    has_comments: bool  # channel with a linked discussion group (a campaign target)

    is_member: bool
    is_admin: bool
    # Can the account write text there. null = unknown (not synced yet) or not applicable (channel: comments go to the
    # linked group).
    can_write: bool | None
    rights: dict[str, Any] | None

    is_excluded: bool
    excluded_reason: str | None
    excluded_at: datetime | None
    consecutive_errors: int
    write_forbidden_errors: int
    is_problem: bool  # in the pool, with N errors in a row (`write_forbidden_errors` > 0 -> offer leaving)
    last_success_at: datetime | None
    last_error_at: datetime | None
    folders: list[FolderRef]


class ChatRef(BaseModel):
    account_id: int
    chat_id: int


ChatAction = Literal["exclude", "include", "leave"]


class ChatActionRequest(BaseModel):
    items: list[ChatRef] = Field(min_length=1, max_length=500)
    action: ChatAction
    reason: str | None = Field(default=None, max_length=200, description="exclude only: a note for the list")


class ChatActionSkipped(BaseModel):
    account_id: int
    chat_id: int
    code: str  # NOT_FOUND / NOT_MEMBER / ACCOUNT_NOT_ACTIVE


class ChatActionResult(BaseModel):
    """`done` = applied; leaving runs in the background (the account leaves one group after another)."""

    done: list[ChatRef]
    skipped: list[ChatActionSkipped]
