from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import (
    ActivityScope,
    CampaignAiMode,
    CampaignStatus,
    PostRotation,
    RecipientStatus,
    ScheduleType,
    SenderMode,
    TargetMode,
    str_enum,
)


class Campaign(TimestampMixin, Base):
    """What to post (posts), where (targets), from whom (accounts) and when (schedule). See docs/modules/posting.md."""

    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    status: Mapped[CampaignStatus] = mapped_column(str_enum(CampaignStatus), default=CampaignStatus.DRAFT, index=True)

    target_mode: Mapped[TargetMode] = mapped_column(str_enum(TargetMode), default=TargetMode.GROUPS)
    sender_mode: Mapped[SenderMode] = mapped_column(str_enum(SenderMode), default=SenderMode.ANY)
    allow_fallback: Mapped[bool] = mapped_column(Boolean, default=True)  # try another account if the chosen fails
    # Private messages to a list of people besides (or instead of) groups and channels (ADR-044).
    direct_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    recipients_total: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # people in the list
    post_rotation: Mapped[PostRotation] = mapped_column(str_enum(PostRotation), default=PostRotation.SEQUENTIAL)

    # Schedule (times in UTC; `timezone` is used to interpret cron and for display)
    schedule_type: Mapped[ScheduleType] = mapped_column(str_enum(ScheduleType), default=ScheduleType.ONCE)
    run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # ONCE
    interval_seconds: Mapped[int | None] = mapped_column(Integer)  # INTERVAL, >= MIN_INTERVAL_SECONDS
    cron: Mapped[str | None] = mapped_column(String(64))  # CRON, e.g. "0 9,18 * * 1-5"
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # What the last planning of a run did, for the panel: {"at", "created", "skipped": [{"chat_id", "reason"}],
    # "skipped_total"}; chat_id 0 = the whole run (e.g. AI_POST_NOT_READY, NO_POSTS).
    last_run_result: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    # Channel comments
    comment_post_offset: Mapped[int] = mapped_column(Integer, default=1)  # 1 = latest post, 2 = previous...
    # The last post of a range (owner, 2026-11-21): a comment under each post from `comment_post_offset` to this one in
    # every run; NULL = only the one post.
    comment_post_offset_to: Mapped[int | None] = mapped_column(Integer)
    skip_already_commented: Mapped[bool] = mapped_column(Boolean, default=True)

    # Message options
    pin: Mapped[bool] = mapped_column(Boolean, default=False)
    silent: Mapped[bool] = mapped_column(Boolean, default=False)
    delete_previous: Mapped[bool] = mapped_column(Boolean, default=False)

    rotation_cursor: Mapped[int] = mapped_column(Integer, default=0)  # next post index for SEQUENTIAL

    # AI generation (ADR-015): a fresh post from the template for every run, `ai_buffer` posts prepared ahead.
    ai_template_id: Mapped[int | None] = mapped_column(ForeignKey("ai_templates.id", ondelete="SET NULL"))
    # Auto-replies to private messages while the campaign runs (ADR-038).
    auto_reply_template_id: Mapped[int | None] = mapped_column(
        ForeignKey("auto_reply_templates.id", ondelete="SET NULL")
    )
    ai_mode: Mapped[CampaignAiMode] = mapped_column(
        str_enum(CampaignAiMode), default=CampaignAiMode.OFF, server_default=CampaignAiMode.OFF.value
    )
    ai_buffer: Mapped[int] = mapped_column(Integer, default=2, server_default="2")

    # Pause between two sends of the same account: random in [min, max] seconds; NULL = default from settings.
    pause_min_seconds: Mapped[int | None] = mapped_column(Integer)
    pause_max_seconds: Mapped[int | None] = mapped_column(Integer)
    # Idle-time activity in these pauses (ADR-018, docs/modules/idle-activity.md)
    idle_activity: Mapped[bool] = mapped_column(Boolean, default=False)
    activity_scope: Mapped[ActivityScope] = mapped_column(str_enum(ActivityScope), default=ActivityScope.BOTH)
    activity_reaction_chance: Mapped[int] = mapped_column(Integer, default=15)  # %
    activity_chat_ids: Mapped[list[int] | None] = mapped_column(JSON)  # Chat.id for scope=SELECTED

    posts: Mapped[list["CampaignPost"]] = relationship(
        cascade="all, delete-orphan", order_by="CampaignPost.position", lazy="selectin"
    )
    accounts: Mapped[list["CampaignAccount"]] = relationship(cascade="all, delete-orphan", lazy="selectin")
    targets: Mapped[list["CampaignTarget"]] = relationship(cascade="all, delete-orphan", lazy="selectin")


class CampaignPost(Base):
    __tablename__ = "campaign_posts"
    __table_args__ = (UniqueConstraint("campaign_id", "post_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer, default=0)


class CampaignAccount(Base):
    __tablename__ = "campaign_accounts"
    __table_args__ = (UniqueConstraint("campaign_id", "account_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"), index=True)


class CampaignTarget(Base):
    """A group or a channel (comments) the campaign sends to, with optional per-target overrides."""

    __tablename__ = "campaign_targets"
    __table_args__ = (UniqueConstraint("campaign_id", "chat_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("tg_accounts.id", ondelete="SET NULL"))  # FIXED mode
    comment_post_offset: Mapped[int | None] = mapped_column(Integer)  # overrides campaign value for this channel
    comment_post_offset_to: Mapped[int | None] = mapped_column(Integer)  # with it: the range of this channel
    last_account_id: Mapped[int | None] = mapped_column(Integer)  # ROUND_ROBIN cursor


class CampaignDue(Base):
    """A chat waiting for its send in the current round of a campaign (ADR-040, "live" sending).

    A run of the campaign only marks its chats as due; the dispatcher (services/posting/dispatch.py) hands them to the
    accounts as they become free, at each account's pace, so nothing is planned hours ahead. `account_id` is set for a
    continuous campaign (every account writes to all its chats) and NULL when the campaign's sender mode chooses the
    account. A chat that is still due is not added again by the next run, so no queue piles up."""

    __tablename__ = "campaign_dues"
    __table_args__ = (UniqueConstraint("campaign_id", "chat_id", "account_id", postgresql_nulls_not_distinct=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"))
    account_id: Mapped[int | None] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"))
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"))
    due_since: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CampaignRecipient(Base):
    """A person a campaign writes to in private messages (ADR-044): what was pasted, and what became of it. Each person
    gets the campaign's post once; the row is the whole state (account, time, result)."""

    __tablename__ = "campaign_recipients"
    __table_args__ = (
        UniqueConstraint("campaign_id", "kind", "value"),
        Index("ix_campaign_recipients_status_scheduled", "status", "scheduled_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # username / phone
    value: Mapped[str] = mapped_column(String(64))  # username without @ (lower case), or the phone as +digits
    raw: Mapped[str] = mapped_column(String(128))  # as the user wrote it

    status: Mapped[RecipientStatus] = mapped_column(
        str_enum(RecipientStatus), default=RecipientStatus.PENDING, index=True
    )
    account_id: Mapped[int | None] = mapped_column(ForeignKey("tg_accounts.id", ondelete="SET NULL"), index=True)
    post_id: Mapped[int | None] = mapped_column(ForeignKey("posts.id", ondelete="SET NULL"))
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    send_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # an interrupted send (ADR-067)
    tg_user_id: Mapped[int | None] = mapped_column(BigInteger)
    tg_message_id: Mapped[int | None] = mapped_column(BigInteger)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_text: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
