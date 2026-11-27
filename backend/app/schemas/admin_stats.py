"""Global statistics for the service owner (docs/modules/admin.md, section 1). Numbers are counted live from the
tables; the period is the last N days up to now (UTC), series are by UTC day."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

from app.models.enums import AccountStatus, PaymentStatus, SubscriptionState
from app.schemas.common import ApiModel


class DayCount(BaseModel):
    day: date
    count: int


class DayAmount(BaseModel):
    day: date
    amount: float


class StatsPeriod(ApiModel):
    start: datetime
    end: datetime
    days: int


# ---- users ----


class StateCount(BaseModel):
    state: SubscriptionState
    users: int


class UsersStats(ApiModel):
    period: StatsPeriod
    total: int
    new: int
    blocked: int
    active_24h: int  # users with a send in the last 24 hours
    active_7d: int
    subscriptions: list[StateCount]  # users by subscription state (no subscription = expired)
    registrations: list[DayCount]


# ---- finance ----


class PlanShare(BaseModel):
    code: str
    name: str
    subscribers: int  # paid, not ended
    revenue: float  # paid in the period


class PaymentRow(ApiModel):
    id: int
    user_id: int
    user_email: str | None
    plan_code: str
    amount: float
    currency: str
    status: PaymentStatus
    created_at: datetime
    paid_at: datetime | None


class FinanceStats(ApiModel):
    period: StatsPeriod
    currency: str
    paid_count: int
    paid_total: float
    mrr: float  # monthly recurring revenue: price per 30 days of every paid, running subscription
    new_payers: int  # their first payment ever is in the period
    renewals: int  # payments of users who had paid before
    churned: int  # paid subscriptions that ended (past the grace period) inside the period
    by_plan: list[PlanShare]
    revenue: list[DayAmount]
    recent: list[PaymentRow]


# ---- Telegram ----


class StatusCount(BaseModel):
    status: str
    count: int


class SendsDay(BaseModel):
    day: date
    sent: int
    failed: int


class TelegramStats(ApiModel):
    period: StatsPeriod
    accounts: int
    by_status: list[StatusCount]
    premium: int
    spam_limited: int
    chats_in_pool: int  # groups some account is a member of and has not excluded
    active_campaigns: int
    sends: list[StatusCount]  # publications of the period by status
    success_rate: float | None  # sent / (sent + failed), percent; null without finished sends
    per_day: float  # sent per day (average over the period)
    series: list[SendsDay]


# ---- errors ----


class ErrorCodeCount(BaseModel):
    code: str
    count: int


class ErrorUser(BaseModel):
    user_id: int
    email: str | None
    failed: int
    sent: int


class ErrorAccount(BaseModel):
    account_id: int
    name: str
    user_id: int
    owner_email: str | None
    failed: int


class ErrorsStats(ApiModel):
    period: StatsPeriod
    failed: int
    top_codes: list[ErrorCodeCount]
    top_users: list[ErrorUser]
    top_accounts: list[ErrorAccount]


# ---- AI ----


class AiKindCount(BaseModel):
    kind: str
    requests: int


class AiUser(BaseModel):
    user_id: int
    email: str | None
    requests: int
    tokens: int
    cost: float


class AiDayCost(BaseModel):
    day: date
    requests: int
    cost: float


class AiStats(ApiModel):
    period: StatsPeriod
    model: str
    requests: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    cost: float  # estimate in USD from the configured prices (AI_PRICE_*)
    by_kind: list[AiKindCount]
    top_users: list[AiUser]
    series: list[AiDayCost]


# ---- system ----


class OpenProblems(BaseModel):
    type: str
    count: int


class SystemStats(ApiModel):
    worker_alive: bool | None  # every worker process answers; null: Redis did not answer
    worker_processes: int  # how many worker processes the accounts are spread over (WORKER_SHARDS, ADR-068)
    worker_processes_alive: int | None  # how many of them answer
    queue_length: int | None  # the jobs of all processes
    connected_clients: int | None  # accounts a worker holds a Telegram connection for
    overdue_sends: int  # planned more than 5 minutes ago and still waiting
    service_errors_24h: int  # sends that failed with an error the service does not know (TG_*)
    open_problems: list[OpenProblems]
    maintenance: bool


class QueueJob(ApiModel):
    """One job in the worker's queue (arq), as the admin overview lists it."""

    id: str
    function: str  # the worker function: publish, join, sync_chats, tick ...
    args: list[str]  # its arguments, shortened
    state: Literal["running", "waiting", "scheduled"]  # running now / due and waiting for a slot / due later
    run_at: datetime | None  # when it is due
    enqueued_at: datetime | None
    tries: int | None
    account_id: int | None  # the Telegram account the job works with, when it is known
    account_name: str | None
    user_id: int | None  # the account's owner
    owner: str | None  # e-mail, else @username, else #id
    process: int  # the worker process whose queue holds it (0 ... WORKER_SHARDS - 1)


class QueueJobs(ApiModel):
    total: int | None  # null: Redis did not answer
    jobs: list[QueueJob]  # running first, then by due time; at most QUEUE_LIST_LIMIT


class ConnectedAccount(ApiModel):
    """An account a worker holds an open Telegram connection for (kept for a while after its last job)."""

    account_id: int
    name: str | None  # null: the account is no longer in the database
    phone: str | None
    username: str | None
    status: AccountStatus | None
    is_premium: bool
    user_id: int | None
    owner: str | None
    worker: str | None  # the worker process that holds it
    process: int  # the worker process the account belongs to (0 ... WORKER_SHARDS - 1)
    lock_expires_in: int | None  # seconds; the worker renews it while the connection is open
    jobs: list[str]  # the account's jobs in the queue now (function names)


class ConnectedAccounts(ApiModel):
    total: int | None  # null: Redis did not answer
    accounts: list[ConnectedAccount]
