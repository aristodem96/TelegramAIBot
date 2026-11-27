"""Global tasks of the service owner (ADR-036): accounts of all users write to one target, ahead of their own work.
Kept apart from campaigns and publications: users never see them."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.models.enums import (
    OwnerContentKind,
    OwnerItemStatus,
    OwnerRunStatus,
    OwnerScheduleKind,
    OwnerTargetKind,
    OwnerTaskStatus,
    str_enum,
)


class OwnerTask(TimestampMixin, Base):
    __tablename__ = "owner_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(255))
    status: Mapped[OwnerTaskStatus] = mapped_column(
        str_enum(OwnerTaskStatus), default=OwnerTaskStatus.ACTIVE, index=True
    )

    target_kind: Mapped[OwnerTargetKind] = mapped_column(str_enum(OwnerTargetKind))
    target: Mapped[str] = mapped_column(String(255))  # as the owner typed it (link / @username)
    auto_join: Mapped[bool] = mapped_column(Boolean, default=True)

    # {"all": bool, "user_ids": [], "plan_codes": [], "premium": bool | None, "countries": [], "account_ids": []}
    executors: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    content_kind: Mapped[OwnerContentKind] = mapped_column(str_enum(OwnerContentKind))
    post_id: Mapped[int | None] = mapped_column(ForeignKey("posts.id", ondelete="SET NULL"))
    ai_task: Mapped[str | None] = mapped_column(Text)  # what to write about
    ai_tone: Mapped[str | None] = mapped_column(String(64))
    ai_language: Mapped[str | None] = mapped_column(String(64))
    ai_length: Mapped[str | None] = mapped_column(String(16))  # short / medium / long

    schedule_kind: Mapped[OwnerScheduleKind] = mapped_column(str_enum(OwnerScheduleKind))
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # once: when; others: not before
    daily_time: Mapped[str | None] = mapped_column(String(5))  # HH:MM
    interval_minutes: Mapped[int | None] = mapped_column(Integer)
    window_from: Mapped[int | None] = mapped_column(Integer)  # hour 0-23, owner's time zone
    window_to: Mapped[int | None] = mapped_column(Integer)  # hour 1-24 (exclusive)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    delay_min: Mapped[int] = mapped_column(Integer, default=30)  # seconds between two accounts
    delay_max: Mapped[int] = mapped_column(Integer, default=90)

    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    runs_count: Mapped[int] = mapped_column(Integer, default=0)


class OwnerTaskRun(TimestampMixin, Base):
    """One pass of a task over its accounts."""

    __tablename__ = "owner_task_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("owner_tasks.id", ondelete="CASCADE"), index=True)
    status: Mapped[OwnerRunStatus] = mapped_column(str_enum(OwnerRunStatus))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)


class OwnerTaskItem(TimestampMixin, Base):
    """One account of one run: the text it writes and what happened."""

    __tablename__ = "owner_task_items"
    __table_args__ = (Index("ix_owner_task_items_status_scheduled", "status", "scheduled_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("owner_task_runs.id", ondelete="CASCADE"), index=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("owner_tasks.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"), index=True)
    status: Mapped[OwnerItemStatus] = mapped_column(str_enum(OwnerItemStatus))
    offset_seconds: Mapped[int] = mapped_column(Integer, default=0)  # delay from the start of sending
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str | None] = mapped_column(Text)
    entities: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    joined: Mapped[bool] = mapped_column(Boolean, default=False)
    send_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # an interrupted send (ADR-067)
    reply_to_post_id: Mapped[int | None] = mapped_column(BigInteger)  # the channel post a comment went under
    tg_message_id: Mapped[int | None] = mapped_column(BigInteger)
    message_link: Mapped[str | None] = mapped_column(String(255))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_text: Mapped[str | None] = mapped_column(Text)
