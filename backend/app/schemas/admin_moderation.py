"""Moderation in the admin area (docs/modules/admin.md, section 3): every account, post, campaign and send of the
service. Never contains sessions, api_hash or proxy credentials."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.models.enums import (
    AccountEventType,
    AccountStatus,
    CampaignAiMode,
    CampaignStatus,
    ChatType,
    PostReview,
    PostSource,
    PublicationStatus,
    ScheduleType,
    SpamStatus,
    TargetMode,
)
from app.schemas.admin import AuditOut
from app.schemas.common import ApiModel

# ---- accounts ----


class AdminAccountRow(ApiModel):
    id: int
    user_id: int
    owner_email: str | None
    name: str
    tg_user_id: int
    phone: str | None
    username: str | None
    is_premium: bool
    premium_until: datetime | None
    phone_country: str | None
    login_country: str | None
    login_country_code: str | None
    status: AccountStatus
    paused_until: datetime | None
    last_error: str | None
    spam_status: SpamStatus | None
    has_proxy: bool
    chats: int  # groups the account is a member of
    failed_24h: int
    last_activity_at: datetime | None  # the last successful send
    created_at: datetime


class AdminAccountChat(ApiModel):
    chat_id: int
    title: str
    username: str | None
    type: ChatType
    is_member: bool
    is_admin: bool
    is_excluded: bool
    excluded_reason: str | None
    consecutive_errors: int
    last_success_at: datetime | None
    last_error_at: datetime | None


class AdminAccountEvent(ApiModel):
    id: int
    type: AccountEventType
    data: dict[str, Any] | None
    created_at: datetime


class AdminAccountDetail(AdminAccountRow):
    has_own_api: bool
    spam_until: datetime | None
    spam_checked_at: datetime | None
    last_connected_at: datetime | None
    active_campaigns: int  # running campaigns that send from this account
    sent_7d: int
    failed_7d: int
    chat_list: list[AdminAccountChat]
    events: list[AdminAccountEvent]
    audit: list[AuditOut]


class ReasonIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500, description="Why; kept in the audit log")

    @field_validator("reason", mode="before")
    @classmethod
    def _stripped(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value  # blanks do not count as a reason


class PauseIn(ReasonIn):
    hours: int = Field(default=24, ge=1, le=24 * 30, description="The account sends nothing for this long")


class ExcludeChatIn(ReasonIn):
    chat_id: int


# ---- content ----


class AdminPostRow(ApiModel):
    id: int
    user_id: int
    owner_email: str | None
    title: str | None
    text_preview: str
    text_length: int
    media_count: int
    source: PostSource
    review_status: PostReview | None
    campaign_id: int | None
    is_blocked: bool
    blocked_reason: str | None
    created_at: datetime


class AdminMedia(BaseModel):
    type: str
    filename: str
    size: int


class AdminPostCampaign(BaseModel):
    id: int
    name: str
    status: CampaignStatus


class AdminPostDetail(AdminPostRow):
    text: str
    media: list[AdminMedia]
    has_premium_content: bool
    blocked_at: datetime | None
    campaigns: list[AdminPostCampaign]  # campaigns that use this post
    publications: int
    audit: list[AuditOut]


class AdminCampaignRow(ApiModel):
    id: int
    user_id: int
    owner_email: str | None
    name: str
    status: CampaignStatus
    target_mode: TargetMode
    schedule_type: ScheduleType
    ai_mode: CampaignAiMode
    next_run_at: datetime | None
    last_run_at: datetime | None
    targets: int
    accounts: int
    posts: int
    sent_7d: int
    failed_7d: int
    created_at: datetime


class AdminCampaignTarget(BaseModel):
    chat_id: int
    title: str
    username: str | None
    type: ChatType
    enabled: bool
    account_name: str | None  # the fixed account of the target


class AdminCampaignAccount(BaseModel):
    account_id: int
    name: str
    status: AccountStatus


class AdminCampaignPost(BaseModel):
    post_id: int
    title: str | None
    text_preview: str
    is_blocked: bool


class AdminCampaignDetail(AdminCampaignRow):
    sender_mode: str
    interval_seconds: int | None
    cron: str | None
    run_at: datetime | None
    starts_at: datetime | None
    ends_at: datetime | None
    timezone: str
    last_run_result: dict[str, Any] | None
    targets_list: list[AdminCampaignTarget]
    accounts_list: list[AdminCampaignAccount]
    posts_list: list[AdminCampaignPost]
    audit: list[AuditOut]


class AdminPublicationRow(ApiModel):
    id: int
    user_id: int
    owner_email: str | None
    status: PublicationStatus
    scheduled_at: datetime
    sent_at: datetime | None
    error_code: str | None
    error_text: str | None
    campaign_id: int | None
    campaign_name: str | None
    account_id: int
    account_name: str
    chat_id: int
    chat_title: str
    post_id: int
    text: str  # the text of the post (first 1000 characters; the post may have been edited since)
    is_comment: bool
    message_url: str | None


class StoppedCampaignOut(BaseModel):
    skipped: int  # queued sends that were cancelled


# ---- session export (7.5, owner only) ----


class SessionExportIn(ReasonIn):
    reason: str = Field(min_length=10, max_length=500, description="Why the session is needed; kept in the audit log")
    format: Literal["string", "file"] = Field(
        default="string", description="`string`: a Telethon StringSession; `file`: a `.session` file (base64)"
    )


class SessionExportOut(BaseModel):
    """The secret itself: shown once, never stored or logged. `content` is the StringSession, or the base64 of the
    `.session` file."""

    format: Literal["string", "file"]
    filename: str
    content: str
    api_id: int | None  # the account's own app credentials; null = the service defaults were used
    api_hash: str | None
