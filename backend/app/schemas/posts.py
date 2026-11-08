from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.models.enums import PostSource, PublicationStatus
from app.schemas.common import ApiModel
from app.schemas.media import MediaKind

HTML_MAX = 30000  # a post is at most 4096 characters; the rest is markup

_ID_FIELDS = ("document_id", "user_id")


def entities_out(entities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Telegram ids (Premium emoji, mentions) are 64-bit: as JSON numbers a browser would round them."""
    return [{k: (str(v) if k in _ID_FIELDS else v) for k, v in e.items()} for e in entities]


class PostMediaOut(BaseModel):
    media_id: int
    type: MediaKind
    size: int
    filename: str


class PostOut(ApiModel):
    id: int
    title: str | None
    text_preview: str  # the first characters of the text, no formatting
    text_length: int
    media: list[PostMediaOut]
    has_premium_content: bool
    premium_fallback: bool
    source: PostSource
    is_blocked: bool
    blocked_reason: str | None = None  # why moderation blocked it (when blocked)
    created_at: datetime
    updated_at: datetime


class PostDetailOut(PostOut):
    html: str  # Telegram-HTML for the editor
    text: str
    # Ids of Premium emoji are strings: they do not fit a JavaScript number.
    entities: list[dict[str, Any]]


class PostCreate(BaseModel):
    html: str = Field(
        max_length=HTML_MAX, description="Telegram-HTML: <b> <i> <u> <s> <tg-spoiler> <a> <code> <pre> ..."
    )
    title: str | None = Field(default=None, max_length=300)
    media_ids: list[int] = Field(default_factory=list, max_length=10, description="Order = order in the album")
    premium_fallback: bool = False
    source: Literal["editor", "ai"] = Field(default="editor", description="`ai` when the text was written by the AI")


class PostUpdate(BaseModel):
    """Only the fields that are sent change; `title: null` clears the title."""

    html: str | None = Field(default=None, max_length=HTML_MAX)
    title: str | None = Field(default=None, max_length=300)
    media_ids: list[int] | None = Field(default=None, max_length=10)
    premium_fallback: bool | None = None


class IssueOut(BaseModel):
    level: Literal["error", "warning"]
    code: str
    message: str
    params: dict[str, Any]


class ValidationOut(BaseModel):
    ok: bool
    issues: list[IssueOut]


class DraftIn(BaseModel):
    html: str = Field(max_length=HTML_MAX)
    media_ids: list[int] = Field(default_factory=list, max_length=10)
    premium_fallback: bool = False


class DraftReport(BaseModel):
    """What the editor shows while typing: the parsed text, and the checks for an account with and without Premium."""

    format_errors: list[str]  # broken HTML: nothing else is checked then
    text: str
    entities: list[dict[str, Any]]
    length: int  # in UTF-16 units, as Telegram counts
    has_premium_content: bool
    regular: ValidationOut | None
    premium: ValidationOut | None


class CheckIn(BaseModel):
    account_id: int
    chat_id: int


class CheckOut(BaseModel):
    """The post for one account and one group: content limits (account's Premium) and the group's rights."""

    ok: bool
    retryable: bool  # only problems that pass by themselves (FloodWait pause, slow mode)
    content: ValidationOut
    preflight: ValidationOut


class SendIn(CheckIn):
    pass


class EmojiOut(BaseModel):
    document_id: str
    char: str


class PublicationOut(ApiModel):
    id: int
    account_id: int
    chat_id: int
    post_id: int
    campaign_id: int | None
    status: PublicationStatus
    scheduled_at: datetime
    sent_at: datetime | None
    attempts: int
    tg_message_id: int | None
    error_code: str | None
    error_text: str | None


# ---- Saved Messages ----


class SavedListIn(BaseModel):
    account_id: int


class SavedMessageOut(BaseModel):
    message_id: int
    date: datetime
    preview: str
    media: list[str]


class SavedListOut(BaseModel):
    id: str
    status: Literal["pending", "done", "failed"]
    items: list[SavedMessageOut]
    error_code: str | None
    error_text: str | None


class SavedImportIn(BaseModel):
    account_id: int
    message_id: int
    title: str | None = Field(default=None, max_length=300)


class SavedImportOut(BaseModel):
    id: str
    status: Literal["pending", "done", "failed"]
    post_id: int | None
    error_code: str | None
    error_text: str | None
