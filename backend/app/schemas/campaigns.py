from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.models.enums import (
    AccountStatus,
    ActivityScope,
    CampaignAiMode,
    CampaignStatus,
    ChatType,
    PostReview,
    PostRotation,
    PostSource,
    RecipientStatus,
    ScheduleType,
    SenderMode,
    TargetMode,
)
from app.schemas.common import ApiModel
from app.services.posting.schedule import MAX_INTERVAL_SECONDS, MIN_INTERVAL_SECONDS


class TargetIn(BaseModel):
    chat_id: int
    enabled: bool = True
    account_id: int | None = Field(default=None, description="sender_mode=fixed: the account that writes to this chat")
    comment_post_offset: int | None = Field(
        default=None, ge=1, le=100, description="Channels: which post to comment (1 = latest); null = the campaign's"
    )
    comment_post_offset_to: int | None = Field(
        default=None, ge=1, le=100, description="With comment_post_offset: comment every post of the range in a run"
    )


class CampaignFields(BaseModel):
    """Everything a campaign has. On create, what is not sent gets the default; on update, only what is sent changes
    (`null` clears the nullable fields: run_at, interval_seconds, cron, starts_at, ends_at, pauses, template ...).
    Lists replace the old ones."""

    name: str | None = Field(default=None, max_length=255)
    target_mode: TargetMode | None = None
    sender_mode: SenderMode | None = None
    allow_fallback: bool | None = None
    post_rotation: PostRotation | None = None

    schedule_type: ScheduleType | None = None
    run_at: datetime | None = Field(default=None, description="ONCE; with a time zone. Empty = start at once")
    interval_seconds: int | None = Field(
        default=None,
        ge=MIN_INTERVAL_SECONDS,
        le=MAX_INTERVAL_SECONDS,
        description="INTERVAL: seconds between runs, from 30 s to a year",
    )
    cron: str | None = Field(default=None, max_length=64, description="e.g. `0 9,18 * * 1-5`, in `timezone`")
    timezone: str | None = Field(default=None, max_length=64)
    starts_at: datetime | None = None
    ends_at: datetime | None = None

    comment_post_offset: int | None = Field(default=None, ge=1, le=100)
    comment_post_offset_to: int | None = Field(
        default=None, ge=1, le=100, description="A comment under each post from comment_post_offset to this one"
    )
    skip_already_commented: bool | None = None
    pin: bool | None = None
    silent: bool | None = None
    delete_previous: bool | None = None

    pause_min_seconds: int | None = Field(default=None, ge=0, le=86400)
    pause_max_seconds: int | None = Field(default=None, ge=0, le=86400)
    idle_activity: bool | None = None
    activity_scope: ActivityScope | None = None
    activity_reaction_chance: int | None = Field(default=None, ge=0, le=100)
    activity_chat_ids: list[int] | None = Field(default=None, max_length=500)

    ai_template_id: int | None = None
    ai_mode: CampaignAiMode | None = None
    ai_buffer: int | None = Field(default=None, ge=1, le=10)
    auto_reply_template_id: int | None = Field(default=None, description="Auto-replies to private messages (ADR-038)")

    post_ids: list[int] | None = Field(default=None, max_length=200)
    account_ids: list[int] | None = Field(default=None, max_length=500)
    targets: list[TargetIn] | None = Field(default=None, max_length=5000)


class CampaignCreate(CampaignFields):
    name: str = Field(min_length=1, max_length=255)  # type: ignore[assignment]


class CampaignUpdate(CampaignFields):
    pass


# ---- output ----


class PublicationStats(BaseModel):
    sent: int
    failed: int
    pending: int  # waiting or being retried
    skipped: int


class SkippedOut(BaseModel):
    chat_id: int  # 0 = the whole run
    chat_title: str | None
    reason: str  # NO_AVAILABLE_ACCOUNT / ACCOUNT_LIMIT / COMMENTS_DISABLED / AI_POST_NOT_READY / NO_POSTS


class LastRunOut(BaseModel):
    at: datetime
    created: int  # sends planned
    skipped: list[SkippedOut]
    skipped_total: int


class CampaignOut(ApiModel):
    id: int
    name: str
    status: CampaignStatus
    target_mode: TargetMode
    sender_mode: SenderMode
    schedule_type: ScheduleType
    next_run_at: datetime | None
    last_run_at: datetime | None
    starts_at: datetime | None
    ends_at: datetime | None
    ai_mode: CampaignAiMode
    direct_enabled: bool = False
    recipients_total: int = 0  # people in the list for private messages
    posts_count: int
    accounts_count: int
    targets_count: int
    pending_review: int  # AI posts waiting for the user's approval
    stats: PublicationStats
    last_run: LastRunOut | None
    created_at: datetime
    updated_at: datetime


class CampaignPostOut(BaseModel):
    post_id: int
    title: str | None
    text_preview: str
    media_count: int


class CampaignAccountOut(BaseModel):
    account_id: int
    name: str
    status: AccountStatus
    is_premium: bool


class CampaignTargetOut(BaseModel):
    chat_id: int
    title: str
    username: str | None
    type: ChatType
    has_comments: bool
    enabled: bool
    account_id: int | None
    comment_post_offset: int | None
    comment_post_offset_to: int | None = None


class AiStateOut(BaseModel):
    template_name: str | None
    ready: int  # approved, not used yet
    pending: int  # waiting for approval


class CampaignDetailOut(CampaignOut):
    allow_fallback: bool
    post_rotation: PostRotation
    run_at: datetime | None
    interval_seconds: int | None
    cron: str | None
    timezone: str
    comment_post_offset: int
    comment_post_offset_to: int | None = None
    skip_already_commented: bool
    pin: bool
    silent: bool
    delete_previous: bool
    pause_min_seconds: int | None
    pause_max_seconds: int | None
    idle_activity: bool
    activity_scope: ActivityScope
    activity_reaction_chance: int
    activity_chat_ids: list[int] | None
    ai_template_id: int | None
    ai_buffer: int
    auto_reply_template_id: int | None
    posts: list[CampaignPostOut]
    accounts: list[CampaignAccountOut]
    targets: list[CampaignTargetOut]
    problems: list[str]  # what is missing before the campaign can start (NO_POSTS / NO_ACCOUNTS / NO_TARGETS ...)
    ai: AiStateOut | None


class ControlOut(BaseModel):
    campaign: CampaignDetailOut
    skipped_sends: int  # pause / stop: sends that were queued and are now skipped


# ---- chats to choose targets from ----


class ChatOptionOut(BaseModel):
    chat_id: int
    title: str
    username: str | None
    type: ChatType
    members_count: int | None
    has_comments: bool
    accounts: int  # selected accounts that are in the chat
    usable_accounts: int  # ... and may send there (not excluded, rights allow)


# ---- AI posts of a campaign ----


class AiPostOut(BaseModel):
    id: int
    title: str | None
    html: str
    text: str
    entities: list[dict[str, Any]]
    length: int
    has_premium_content: bool
    review_status: PostReview | None
    source: PostSource
    used_at: datetime | None
    created_at: datetime


class ReviewIn(BaseModel):
    post_ids: list[int] = Field(min_length=1, max_length=100)
    action: Literal["approve", "reject"]


class ReviewOut(BaseModel):
    changed: int


class GenerateOut(BaseModel):
    created: int  # new posts (0 = the buffer is full)
    ready: int
    pending: int


class ScheduleCheckIn(BaseModel):
    """The parts of the form that decide whether the schedule fits the accounts' pace (nothing is saved)."""

    account_ids: list[int] = Field(default_factory=list, max_length=500)
    targets: list[TargetIn] = Field(default_factory=list, max_length=5000)
    target_mode: TargetMode = TargetMode.GROUPS
    sender_mode: SenderMode = SenderMode.ANY
    allow_fallback: bool = True
    pause_min_seconds: int | None = Field(default=None, ge=0, le=86400)
    pause_max_seconds: int | None = Field(default=None, ge=0, le=86400)
    idle_activity: bool = False
    schedule_type: ScheduleType = ScheduleType.ONCE
    interval_seconds: int | None = Field(default=None, ge=1, le=MAX_INTERVAL_SECONDS)
    cron: str | None = Field(default=None, max_length=64)
    timezone: str = Field(default="UTC", max_length=64)


class ScheduleCheckOut(BaseModel):
    """How long one round over all chats takes for the busiest account (ADR-040). Shown only: runs that come more often
    skip the chats still waiting for their previous post."""

    repeating: bool  # false for a one-time campaign
    required_seconds: int  # one round over all chats for the busiest account: pause and hourly / daily limits
    current_seconds: int | None  # the shortest gap between runs of the schedule
    sends_per_account: int
    pause_seconds: int  # the busiest account's pace: its pause, or slower when its hourly limit says so
    wanted_seconds: int  # the pause asked for; pause_seconds > wanted_seconds = the hourly limit slows it down
    limit_per_hour: int  # the busiest account's sending limits in force (0 = none)
    limit_per_day: int
    account_id: int | None
    account_name: str | None


class RecipientsIn(BaseModel):
    """People to write to in private messages: @username, t.me/username or +phone, one or several per line."""

    text: str = Field(min_length=1, max_length=400_000)


class RecipientRejected(BaseModel):
    raw: str
    code: str  # INVALID / ID_NOT_SUPPORTED / LIMIT


class RecipientsAddOut(BaseModel):
    added: int
    duplicates: int
    rejected: list[RecipientRejected]
    total: int  # in the campaign's list now


class RecipientsClearedOut(BaseModel):
    removed: int  # people nothing was sent to yet
    total: int  # left in the list


class RecipientOut(ApiModel):
    id: int
    kind: str  # username / phone
    raw: str
    status: RecipientStatus
    account_id: int | None
    account_name: str | None = None
    scheduled_at: datetime | None
    sent_at: datetime | None
    error_code: str | None
    error_text: str | None


class RecipientCountsOut(BaseModel):
    pending: int
    queued: int
    sent: int
    failed: int
    skipped: int
