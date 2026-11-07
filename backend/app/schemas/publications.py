from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import ChatType, PublicationStatus


class PublicationRowOut(BaseModel):
    """One send of a post by an account to a chat, with names instead of bare ids (for the history list)."""

    id: int
    status: PublicationStatus
    scheduled_at: datetime
    sent_at: datetime | None
    attempts: int
    error_code: str | None
    error_text: str | None

    campaign_id: int | None
    campaign_name: str | None
    account_id: int
    account_name: str
    chat_id: int
    chat_title: str
    chat_type: ChatType
    chat_username: str | None
    post_id: int
    post_title: str | None
    post_preview: str  # the first characters of the text (the post itself can be edited or gone later)

    is_comment: bool  # a comment under a channel post
    tg_message_id: int | None
    message_url: str | None  # t.me link to the sent message; null when Telegram gives none (basic groups, unsent)
    can_retry: bool  # failed / skipped: the owner may queue the same send again


class PublicationCount(BaseModel):
    status: PublicationStatus
    count: int


class ErrorCount(BaseModel):
    code: str
    count: int


class PublicationSummaryOut(BaseModel):
    """Counts for the same filters as the list, except `status` / `error_code`: they feed the status chips and the
    error filter."""

    by_status: list[PublicationCount]
    errors: list[ErrorCount]  # error codes present in the selection, most frequent first


class RetryRequest(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=200)


class RetrySkipped(BaseModel):
    id: int
    code: str  # NOT_FOUND / PUBLICATION_NOT_RETRYABLE / POST_BLOCKED / ACCOUNT_NOT_ACTIVE


class RetryResult(BaseModel):
    """`done` are queued again and go out with the worker's next tick (about a minute)."""

    done: list[int]
    skipped: list[RetrySkipped]
