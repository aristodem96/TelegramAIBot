from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.models.enums import ChatType
from app.schemas.common import ApiModel
from app.schemas.jobs import JobRef


class FolderRef(BaseModel):
    id: int
    title: str


class FolderChatOut(BaseModel):
    chat_id: int  # internal id
    title: str
    type: ChatType
    is_member: bool  # false = the account has left it already


class FolderOut(ApiModel):
    """A Telegram folder of an account; `chats_count` = its chats the service knows (synced)."""

    id: int
    account_id: int
    account_name: str
    title: str
    emoticon: str | None
    is_chatlist: bool  # added by an addlist link
    invite_links: list[str] = []  # share links (t.me/addlist/...) the account made of it
    # Other accounts of the user that have this shared folder (by its link): "update on all" delivers new chats to them.
    shared_accounts: int = 0
    chats_count: int
    members_count: int  # of them, the account is still in
    chats: list[FolderChatOut]
    synced_at: datetime | None


class FolderLeaveRequest(BaseModel):
    folder_ids: list[int] = Field(min_length=1, max_length=100)
    leave_chats: bool = Field(default=True, description="also leave the groups of the folder; false = only the folder")


class FolderLeaveSkipped(BaseModel):
    folder_id: int
    code: str  # NOT_FOUND / ACCOUNT_NOT_ACTIVE


class FolderLeaveResult(BaseModel):
    """`done` = queued; the work runs in the background (one account does it group after group)."""

    done: list[int]
    skipped: list[FolderLeaveSkipped]
    jobs: list[JobRef] = []  # the groups left one by one and the folder: follow them with `GET /jobs`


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
    jobs: list[JobRef] = []  # the groups left one by one: follow them with `GET /jobs`


class ChatAccountOut(BaseModel):
    """One account of the user in the chat (the list per chat)."""

    account_id: int
    account_name: str
    is_member: bool
    is_admin: bool
    can_write: bool | None
    is_excluded: bool
    excluded_reason: str | None
    consecutive_errors: int
    write_forbidden_errors: int
    is_problem: bool
    last_success_at: datetime | None
    folders: list[FolderRef]


class ChatGroupOut(BaseModel):
    """One chat with the user's accounts in it (no row per account) and its activity (ADR-039)."""

    chat_id: int
    tg_chat_id: int
    type: ChatType
    title: str
    username: str | None
    members_count: int | None
    slowmode_seconds: int
    has_comments: bool
    messages_24h: int | None  # posts for a channel; null = not checked yet
    activity_checked_at: datetime | None
    accounts: list[ChatAccountOut]  # the accounts that match the filters


class ActivityCheckIn(BaseModel):
    chat_ids: list[int] = Field(min_length=1, max_length=300)


class ActivityCheckOut(ApiModel):
    id: str
    total: int  # chats that will be measured
    done: int
    failed: int
    missing: list[int]  # chats no working account of the user is in (not measured)
    errors: dict[str, int]  # code -> chats
    finished: bool


class FolderShareResult(BaseModel):
    """The owner refreshes the folder's links, then every other account with the folder joins its new chats, one
    after another with pauses. Follow the jobs with `GET /jobs`."""

    accounts: int  # other accounts that get the new chats
    jobs: list[JobRef] = []
