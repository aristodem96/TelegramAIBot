from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.enums import AccountStatus, CampaignStatus, ChatType, ScheduleType


class PeriodOut(BaseModel):
    """The period the numbers are for: `date_from` inclusive, `date_to` exclusive; series buckets are in `timezone`."""

    date_from: datetime
    date_to: datetime
    bucket: Literal["hour", "day"]
    timezone: str


class Totals(BaseModel):
    """Sends by outcome. `queued` = waiting for the worker or for a retry. `success_rate` = sent / (sent + failed),
    in %; null when nothing was sent or failed."""

    sent: int
    failed: int
    skipped: int
    queued: int
    success_rate: float | None


class SeriesPoint(BaseModel):
    t: str  # start of the bucket in the user's time zone: `2026-11-07` (day) or `2026-11-07T13:00` (hour)
    sent: int
    failed: int
    skipped: int


class AccountsBlock(BaseModel):
    total: int
    active: int
    paused: int
    dead: int
    disconnected: int
    premium: int
    regular: int


class CampaignsBlock(BaseModel):
    active: int
    paused: int
    draft: int
    finished: int


class OverviewOut(BaseModel):
    period: PeriodOut
    totals: Totals
    series: list[SeriesPoint]
    accounts: AccountsBlock
    campaigns: CampaignsBlock


class ErrorRef(BaseModel):
    """The last error of an object; the panel explains `code` (pubError.*) and shows `text` as a fallback."""

    code: str
    text: str | None
    at: datetime
    chat_id: int | None = None
    chat_title: str | None = None


class FloodStats(BaseModel):
    count: int
    seconds: int  # total pause time
    last_at: datetime | None


class AccountChatsBlock(BaseModel):
    """Chats of an account by state of the sending pool."""

    active: int
    excluded: int
    problem: int  # errors in a row >= EXCLUSION_SUGGEST_THRESHOLD
    left: int


class AccountStatsOut(BaseModel):
    id: int
    name: str
    status: AccountStatus
    paused_until: datetime | None
    is_premium: bool
    premium_checked_at: datetime | None
    last_connected_at: datetime | None
    totals: Totals
    flood: FloodStats
    chats: AccountChatsBlock
    last_error: ErrorRef | None  # the latest failed / retried send of the account, any time


class PremiumChange(BaseModel):
    at: datetime
    is_premium: bool


class FloodEvent(BaseModel):
    at: datetime
    seconds: int
    code: str | None


class ErrorGroup(BaseModel):
    """One kind of error in a selection. `category` (`chat_forbidden`, `chat_gone`, `account_pause` …) tells which
    actions help (exclude / leave a group, check the account); null for codes outside the Telegram catalog."""

    code: str
    category: str | None
    count: int
    accounts: int
    chats: int
    last_at: datetime


class AccountChatStatsOut(BaseModel):
    """How one account works in one chat."""

    chat_id: int
    title: str
    username: str | None
    type: ChatType
    is_member: bool
    is_excluded: bool
    excluded_reason: str | None
    can_write: bool | None  # null: unknown or a channel
    is_problem: bool
    consecutive_errors: int
    write_forbidden_errors: int
    totals: Totals
    last_success_at: datetime | None
    last_error_at: datetime | None
    last_error: ErrorRef | None


class AccountStatsDetailOut(AccountStatsOut):
    period: PeriodOut
    series: list[SeriesPoint]
    premium_history: list[PremiumChange]  # newest first
    flood_events: list[FloodEvent]  # newest first, in the period
    errors: list[ErrorGroup]
    chat_stats: list[AccountChatStatsOut]  # problems first; at most 500
    chat_stats_total: int


class ChatStatsOut(BaseModel):
    id: int
    title: str
    username: str | None
    type: ChatType
    members_count: int | None
    slowmode_seconds: int
    restrictions: list[str]  # group-wide bans that matter for posts: `send_media`, `embed_links` …
    accounts: int  # the user's accounts that are members
    senders: int  # of them, accounts that sent something in the period
    excluded: int  # accounts for which the chat is excluded from sending
    blocked: int  # accounts that cannot write there (banned / restricted / text forbidden)
    totals: Totals
    last_success_at: datetime | None  # latest successful send of any of the user's accounts, any time
    last_error: ErrorRef | None


class ChatAccountStatsOut(BaseModel):
    account_id: int
    account_name: str
    account_status: AccountStatus
    is_premium: bool
    is_member: bool
    is_excluded: bool
    excluded_reason: str | None
    can_write: bool | None
    is_problem: bool
    consecutive_errors: int
    write_forbidden_errors: int
    totals: Totals
    last_success_at: datetime | None
    last_error_at: datetime | None


class ChatStatsDetailOut(ChatStatsOut):
    period: PeriodOut
    series: list[SeriesPoint]
    errors: list[ErrorGroup]
    account_stats: list[ChatAccountStatsOut]


class CampaignStatsOut(BaseModel):
    id: int
    name: str
    status: CampaignStatus
    schedule_type: ScheduleType
    next_run_at: datetime | None
    last_run_at: datetime | None
    totals: Totals  # in the period


class CampaignChatStats(BaseModel):
    chat_id: int
    title: str
    type: ChatType
    totals: Totals
    last_at: datetime | None  # latest send of the campaign there (planned time)


class CampaignAccountStats(BaseModel):
    account_id: int
    account_name: str
    is_premium: bool
    totals: Totals


class CampaignProgress(BaseModel):
    """All time: how much of what the campaign created has gone out."""

    planned: int
    sent: int
    failed: int
    skipped: int
    queued: int
    percent_done: float | None  # (sent + failed + skipped) / planned, in %


class CampaignStatsDetailOut(CampaignStatsOut):
    period: PeriodOut
    progress: CampaignProgress
    series: list[SeriesPoint]
    by_chat: list[CampaignChatStats] = Field(description="Most problematic first; at most 200")
    by_account: list[CampaignAccountStats]
    errors: list[ErrorGroup]
    next_runs: list[datetime] = Field(description="Upcoming runs by the schedule (up to 5); empty if not active")
    skipped_last_run: int = Field(description="Targets the last planning skipped (reasons: the campaign page)")


class ErrorSummaryOut(BaseModel):
    period: PeriodOut
    total: int
    groups: list[ErrorGroup]
