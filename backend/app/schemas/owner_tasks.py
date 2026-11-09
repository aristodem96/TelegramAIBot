"""Global tasks of the service owner (ADR-036)."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.models.enums import (
    AccountStatus,
    OwnerContentKind,
    OwnerItemStatus,
    OwnerRunStatus,
    OwnerScheduleKind,
    OwnerTargetKind,
    OwnerTaskStatus,
)
from app.schemas.common import ApiModel


class OwnerExecutors(BaseModel):
    """Who writes: every account, a filter (all conditions together) or chosen accounts."""

    mode: Literal["all", "filter", "accounts"] = "all"
    user_ids: list[int] = Field(default_factory=list, max_length=1000)
    plan_codes: list[str] = Field(default_factory=list, max_length=20)
    premium: bool | None = None
    countries: list[str] = Field(default_factory=list, max_length=100)
    account_ids: list[int] = Field(default_factory=list, max_length=5000)


class OwnerTaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    target_kind: OwnerTargetKind
    target: str = Field(min_length=1, max_length=255)
    auto_join: bool = True
    executors: OwnerExecutors = Field(default_factory=OwnerExecutors)
    content_kind: OwnerContentKind
    post_id: int | None = None
    ai_task: str | None = Field(default=None, max_length=4000)
    ai_tone: str | None = Field(default=None, max_length=64)
    ai_language: str | None = Field(default=None, max_length=64)
    ai_length: Literal["short", "medium", "long"] | None = "medium"
    schedule_kind: OwnerScheduleKind = OwnerScheduleKind.ONCE
    start_at: datetime | None = None
    daily_time: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    interval_minutes: int | None = Field(default=None, ge=5, le=7 * 24 * 60)
    window_from: int | None = Field(default=None, ge=0, le=23)
    window_to: int | None = Field(default=None, ge=1, le=24)
    ends_at: datetime | None = None
    timezone: str | None = Field(default=None, max_length=64)  # empty = the owner's time zone
    delay_min: int = Field(default=30, ge=0, le=3600)
    delay_max: int = Field(default=90, ge=0, le=3600)


class OwnerRunOut(ApiModel):
    id: int
    status: OwnerRunStatus
    started_at: datetime
    finished_at: datetime | None
    error: str | None
    counts: dict[str, int] = Field(default_factory=dict)  # item status -> number


class OwnerTaskOut(ApiModel):
    id: int
    title: str
    status: OwnerTaskStatus
    target_kind: OwnerTargetKind
    target: str
    auto_join: bool
    executors: dict[str, Any]
    content_kind: OwnerContentKind
    post_id: int | None
    ai_task: str | None
    ai_tone: str | None
    ai_language: str | None
    ai_length: str | None
    schedule_kind: OwnerScheduleKind
    start_at: datetime | None
    daily_time: str | None
    interval_minutes: int | None
    window_from: int | None
    window_to: int | None
    ends_at: datetime | None
    timezone: str
    delay_min: int
    delay_max: int
    next_run_at: datetime | None
    last_run_at: datetime | None
    runs_count: int
    created_at: datetime
    last_run: OwnerRunOut | None = None


class OwnerTaskDetail(OwnerTaskOut):
    runs: list[OwnerRunOut] = Field(default_factory=list)


class OwnerItemOut(ApiModel):
    id: int
    account_id: int
    account_name: str
    account_status: AccountStatus
    user_id: int
    user_email: str | None
    status: OwnerItemStatus
    scheduled_at: datetime | None
    sent_at: datetime | None
    attempts: int
    text: str | None
    joined: bool
    message_link: str | None
    error_code: str | None
    error_text: str | None


class ExecutorsPreview(BaseModel):
    accounts: int
    users: int
    skipped: int  # dead, disconnected, spam block or a long Telegram pause right now


class OwnerOption(BaseModel):
    code: str
    name: str


class OwnerTaskOptions(BaseModel):
    plans: list[OwnerOption]
    countries: list[OwnerOption]  # code -> accounts (in name)


class StopAllOut(BaseModel):
    tasks: int
    items: int
