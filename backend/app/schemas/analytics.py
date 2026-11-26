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


# ---- activity and limits (ADR-050) ----

ActionKind = Literal["message", "comment", "direct", "join", "leave", "dialog", "reply"]
IncidentKind = Literal["flood_wait", "peer_flood", "spam_limited", "spam_blocked", "dead", "frozen"]


class ActionAmounts(BaseModel):
    """How many actions of each kind: `message` = a post in a group, `comment` = a comment under a channel post,
    `direct` = a private message to a person, `join` / `leave` = a group joined / left, `dialog` = a message to
    another account of the user, `reply` = an auto-reply to a person who wrote first (ADR-064)."""

    message: int = 0
    comment: int = 0
    direct: int = 0
    join: int = 0
    leave: int = 0
    dialog: int = 0
    reply: int = 0


class ActivityPoint(ActionAmounts):
    t: str  # as in `SeriesPoint`


class ActivityMarker(BaseModel):
    t: str
    kind: IncidentKind


class IncidentOut(BaseModel):
    """One moment Telegram limited the account and what the account had done before it."""

    at: datetime
    kind: IncidentKind
    during: str | None  # what the account was doing: `join`, `direct`, `interaction` ...; null for a group send
    code: str | None
    seconds: int | None  # the wait Telegram asked for
    repeats: int  # the same incident again within half an hour (not counted separately)
    before_10m: ActionAmounts  # a burst right before it (ADR-064)
    before_1h: ActionAmounts
    before_6h: ActionAmounts
    before_24h: ActionAmounts
    before_7d: ActionAmounts
    peak_1h: int  # the most sends (posts, comments, private, replies) in any 60 minutes of the 24 hours before
    run_actions: int  # actions in a row (pauses shorter than 30 minutes) up to the incident
    run_minutes: int
    hours_since_previous: float | None  # since the previous incident of this account (a month back at most)
    account_age_days: int  # of the account in the service


class AccountActivityOut(BaseModel):
    period: PeriodOut
    series: list[ActivityPoint]
    markers: list[ActivityMarker]
    incidents: list[IncidentOut]  # newest first
    totals: ActionAmounts


class Spread(BaseModel):
    min: int
    p25: int
    median: int
    p75: int
    max: int


class TypicalBefore(BaseModel):
    """Incidents of one kind in all the accounts and the typical amounts in the 24 hours before them."""

    kind: IncidentKind
    incidents: int
    accounts: int
    before_24h: dict[ActionKind, Spread]  # only the actions that happened before at least one of them


class DayStats(BaseModel):
    days: int  # account-days with this action
    spread: Spread | None


class DayCompare(BaseModel):
    """How much of an action an account did in a day without an incident and in a day with one."""

    action: ActionKind
    ok: DayStats
    trouble: DayStats


SendKind = Literal["all", "message", "comment", "direct", "reply"]
LineWindow = Literal["1h", "24h"]
AgeGroup = Literal["all", "0-7", "7-30", "30-90", "90+"]
LineIncident = Literal["all", "frozen"]  # what counts as a block: every serious incident, or only a freeze (ADR-065)


class RiskBucket(BaseModel):
    """Hours of accounts that had sent `low`..`high` messages in the window before (null `high`: and more), and how
    often a serious incident came within the 24 hours after such an hour (ADR-064)."""

    low: int
    high: int | None
    windows: int  # account-hours with this load
    incidents: int  # different serious incidents that came within 24 h after such an hour
    risk: float  # 0-1: the share of these hours followed by a serious incident within 24 h
    enough: bool  # enough hours to trust the share


class RiskLine(BaseModel):
    """The line before a block for one kind of send, window and age of account (ADR-064): the most sends in the
    window that still kept the risk near the risk of a light load. `status`: `found` - above it the risk jumps;
    `not_reached` - no jump yet, `line` is the most that was tried; `few_data` - too few incidents to say."""

    kind: SendKind
    window: LineWindow
    age: AgeGroup
    incident: LineIncident = "all"
    status: Literal["found", "not_reached", "few_data"]
    line: int | None
    base_risk: float | None  # the risk at a light load (the first bucket above zero with enough hours)
    accounts: int
    incidents: int
    buckets: list[RiskBucket]


class LimitsOut(BaseModel):
    period: PeriodOut
    accounts: int
    incidents: int
    kinds: list[TypicalBefore]
    days: list[DayCompare]
    lines: list[RiskLine] = []  # the line before a block per kind, window and age (ADR-064)


class ServiceLimitsOut(LimitsOut):
    """The same over every account of the service, worked out with the health snapshots (admin, ADR-064)."""

    computed_at: datetime | None
