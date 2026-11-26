from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.models.enums import AccountEventType, AccountStatus, ImportItemStatus, SpamStatus
from app.schemas.common import ApiModel
from app.schemas.jobs import JobRef


class AccountOut(ApiModel):
    """An account as the panel sees it. Never contains the session, api_hash or proxy credentials."""

    id: int
    tg_user_id: int
    phone: str | None
    username: str | None
    first_name: str | None
    last_name: str | None = None
    note: str | None = None  # the user's own note (ADR-061)
    health_rating: int | None = None  # 0-100, the health rating (ADR-063); none until the first snapshot
    health_trend: int | None = None  # its change over the last 7 days
    bio: str | None = None  # as last read from Telegram; with `profile_read_at` null = not read yet
    photo_count: int | None = None
    profile_read_at: datetime | None = None
    is_premium: bool
    premium_since: datetime | None  # when the service saw Premium appear (ADR-034); null = unknown
    premium_until: datetime | None  # when it ends, as given by the user; null = unknown
    # Country (ADR-033): of the phone number (ISO) and where the session logs in from as Telegram reports it.
    phone_country: str | None
    login_country: str | None  # the name as Telegram writes it
    login_country_code: str | None  # ISO, when recognised
    login_checked_at: datetime | None

    status: AccountStatus
    paused_until: datetime | None
    last_error: str | None
    spam_status: SpamStatus | None
    spam_until: datetime | None
    spam_checked_at: datetime | None
    # Frozen by Telegram (ADR-065, `last_error` FROZEN): since when, deleted when unless appealed, where to appeal.
    frozen_since: datetime | None = None
    frozen_until: datetime | None = None
    freeze_appeal_url: str | None = None

    has_own_api: bool  # own api_id / api_hash (otherwise the service defaults are used)
    has_proxy: bool

    # Backup session (ADR-043): a second authorization used when the main one dies.
    has_backup_session: bool = False
    backup_created_at: datetime | None = None
    backup_confirmed: bool = False  # Telegram's confirmation of the new session (needs a main session older than 24 h)
    backup_checked_at: datetime | None = None
    backup_error: str | None = None  # why the last attempt failed, or why the backup was lost
    # ADR-055: the service keeps a backup for every account. When it should be there (null = it is), and whether
    # Premium for this account is paid through it (an iPhone app, or Telegram refused the main session).
    backup_ready_at: datetime | None = None
    pays_via_backup: bool = False
    payment_ready: bool = False

    # Privacy as last read from Telegram; null = not read yet.
    phone_hidden: bool | None = None  # nobody sees the phone number
    calls_blocked: bool | None = None  # nobody may call
    privacy_checked_at: datetime | None = None

    # Own sending pace / limits; null = defaults, 0 = no limit.
    send_interval_seconds: int | None
    max_messages_per_hour: int | None
    max_messages_per_day: int | None
    max_comments_per_hour: int | None
    max_comments_per_day: int | None
    max_direct_per_hour: int | None  # private messages to recipients (ADR-044)
    max_direct_per_day: int | None

    chats_count: int  # chats the account is a member of
    last_connected_at: datetime | None
    chats_synced_at: datetime | None
    created_at: datetime


# ---- details, connection, limits ----


class ProxyIn(BaseModel):
    type: Literal["socks5", "http", "mtproto"]
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(ge=1, le=65535)
    username: str | None = Field(default=None, max_length=128)
    password: str | None = Field(default=None, max_length=128)
    secret: str | None = Field(default=None, max_length=256)  # mtproto only


class ProxyCheckRequest(BaseModel):
    """A proxy to try before an account is put behind it. For an account that already has one, `account_id` lets a
    secret that is not typed again (password / MTProto secret) be taken from the stored proxy."""

    proxy: ProxyIn
    account_id: int | None = None


class ProxyCheckOut(BaseModel):
    ok: bool  # reachable, Telegram answers, nothing suspicious
    type: str
    exit_ip: str | None
    country: str | None  # a name, only when the place came from ip-api (`country_code` is the one to show)
    country_code: str | None  # ISO: ipinfo.io's place, ip-api's when ipinfo did not answer
    other_country_code: str | None  # ip-api's country when it disagrees (note GEO_MISMATCH)
    leased: bool | None  # the address registry names the block as leased (note LEASED)
    city: str | None
    org: str | None  # the network the address belongs to
    hosting: bool | None  # a datacenter, not a home or mobile network
    mobile: bool | None
    known_proxy: bool | None
    rotates: bool | None  # the exit address changed between requests
    telegram_ok: bool
    telegram_ms: int | None
    notes: list[str]  # DATACENTER / ROTATING / KNOWN_PROXY / LEASED / GEO_MISMATCH / SLOW / NO_TELEGRAM / TIMEOUT / ...


class ProxyOut(BaseModel):
    """The proxy without its secrets."""

    type: str
    host: str
    port: int
    has_auth: bool


class AccountDetailOut(AccountOut):
    api_id: int | None  # own api_id (the hash is never returned)
    proxy: ProxyOut | None
    lang_code: str | None  # client language from the session's .json; @SpamBot answers in it
    avatar: str | None = None  # the current profile photo, small, as a `data:image/jpeg;base64,…` address


class AccountUpdate(BaseModel):
    """Connection settings. Only the fields that are sent change; `null` clears: api_id + api_hash both null -> service
    defaults, proxy null -> no proxy. A proxy sent without a password keeps the stored one (same user name)."""

    api_id: int | None = Field(default=None, ge=1)
    api_hash: str | None = Field(default=None, min_length=8, max_length=64)
    proxy: ProxyIn | None = None
    note: str | None = Field(default=None, max_length=500, description="The user's own note; empty or null clears it")


class LimitsUpdate(BaseModel):
    """Pace and limits of the chosen accounts. Only the fields that are sent change; `null` = back to the default,
    0 = no limit."""

    ids: list[int] = Field(min_length=1, max_length=500)
    send_interval_seconds: int | None = Field(default=None, ge=0, le=86400)
    max_messages_per_hour: int | None = Field(default=None, ge=0, le=100000)
    max_messages_per_day: int | None = Field(default=None, ge=0, le=100000)
    max_comments_per_hour: int | None = Field(default=None, ge=0, le=100000)
    max_comments_per_day: int | None = Field(default=None, ge=0, le=100000)
    max_direct_per_hour: int | None = Field(default=None, ge=0, le=100000)
    max_direct_per_day: int | None = Field(default=None, ge=0, le=100000)


AccountAction = Literal[
    "sync",
    "spamcheck",
    "refresh",
    "deactivate",
    "reactivate",
    "resume",
    "delete",
    "backup_create",
    "backup_check",
    "backup_remove",
    "backup_failover",
]


class ActionRequest(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    action: AccountAction
    log_out: bool = Field(default=False, description="delete only: also end the Telegram session (a few accounts)")
    replace: bool = Field(default=False, description="backup_create only: make a new backup although there is one")


class ActionSkipped(BaseModel):
    id: int
    code: str  # NOT_FOUND / ACCOUNT_NOT_ACTIVE / ACCOUNT_DEAD / NOT_DISCONNECTED / DISABLED_BY_ADMIN / NOT_PAUSED / ...


class PrivacyRequest(BaseModel):
    """Set what others may see and do: only the given fields are changed; none given = just read the current state."""

    ids: list[int] = Field(min_length=1, max_length=500)
    hide_phone: bool | None = Field(default=None, description="true = nobody sees the phone number and finds by it")
    block_calls: bool | None = Field(default=None, description="true = nobody may call the account")


class PhotosClearRequest(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)


class ActionResult(BaseModel):
    """`done` = started or applied (sync, @SpamBot check and refresh run in the background: watch the account list)."""

    done: list[int]
    skipped: list[ActionSkipped]
    jobs: list[JobRef] = []  # background jobs to follow: `GET /jobs?ids=` until they are done


class EventOut(ApiModel):
    id: int
    type: AccountEventType
    data: dict[str, Any] | None
    created_at: datetime


# ---- phone login ----


class LoginStart(BaseModel):
    phone: str = Field(max_length=32)
    api_id: int | None = Field(default=None, ge=1)
    api_hash: str | None = Field(default=None, min_length=8, max_length=64)
    proxy: ProxyIn | None = None


class LoginStarted(BaseModel):
    login_id: str


class LoginComplete(BaseModel):
    login_id: str = Field(max_length=64)
    code: str | None = Field(default=None, max_length=16)
    password: str | None = Field(default=None, max_length=256)  # 2FA; used once, never stored


# ---- bulk import ----


class ImportOptions(BaseModel):
    api_id: int | None = Field(default=None, ge=1)
    api_hash: str | None = Field(default=None, min_length=8, max_length=64)
    proxy: ProxyIn | None = None


class ImportItemOut(ApiModel):
    id: int
    filename: str
    has_json: bool
    status: ImportItemStatus
    account_id: int | None
    error_code: str | None
    error_text: str | None


class ImportBatchOut(BaseModel):
    id: int
    created_at: datetime
    total: int
    pending: int
    done: int
    failed: int
    finished: bool
    items: list[ImportItemOut]


class CountryCount(ApiModel):
    """How many accounts have a phone number of this country; `code` null = unknown."""

    code: str | None
    accounts: int


# ---- access to the account: Telegram codes, sessions, Premium term (ADR-034) ----


class TelegramMessageOut(ApiModel):
    message_id: int
    date: datetime
    text: str
    code: str | None  # the login code found in the text


class TelegramCodesOut(ApiModel):
    """The latest messages from Telegram (777000), newest first; read live by the worker, never stored."""

    id: str
    status: Literal["pending", "done", "failed"]
    items: list[TelegramMessageOut]
    error_code: str | None
    error_text: str | None


class SessionOut(ApiModel):
    hash: str  # 64-bit id of the session (a string: JS numbers are not precise enough)
    current: bool  # the session of this service: cannot be ended from the panel
    device: str
    platform: str
    system: str
    app: str
    created: datetime | None
    active: datetime | None
    place: str | None  # "City, Country" as Telegram writes it
    country_code: str | None
    ip: str | None  # not shown for the service's own session (the proxy address is a secret)


class SessionsOut(ApiModel):
    id: str
    status: Literal["pending", "done", "failed"]
    items: list[SessionOut]
    error_code: str | None
    error_text: str | None


class SessionResetIn(BaseModel):
    hash: str = Field(pattern=r"^-?\d{1,20}$")


class SessionResetOut(ApiModel):
    id: str
    status: Literal["pending", "done", "failed"]
    error_code: str | None
    error_text: str | None


class PremiumTermIn(BaseModel):
    """When the account's Premium ends: a date, or a number of months from when the service saw it appear (or from
    now when that is unknown). Both null = unknown."""

    until: datetime | None = None
    months: int | None = Field(default=None, ge=1, le=12)


class HealthReason(BaseModel):
    factor: str  # young / recent_incident / sends_1d / joins_1d / ... (ADR-063); "dead" for a dead account
    points: int  # < 0: costs the account this many rating points; > 0: helps


class HealthPoint(BaseModel):
    day: date
    rating: int


class HealthModelOut(BaseModel):
    version: str
    learned: bool  # false: the expert weights, the model is still learning
    incidents_learned: int  # labelled snapshots with an incident, all accounts
    incidents_needed: int  # before the first learned model
    snapshots_labelled: int


class AccountHealthOut(BaseModel):
    """The health rating of an account (ADR-063): the risk of a serious incident within 7 days as 0-100."""

    rating: int | None
    trend: int | None
    risk: float | None
    zone: str | None  # healthy (>= 70) / risk (40-69) / critical (< 40)
    reasons: list[HealthReason]
    history: list[HealthPoint]  # the last 30 days
    updated_at: datetime | None
    # Stage 3: the safe amount a day per action (message / comment / direct / join; null: too little data) and
    # advice [{code: rest | slow_down | no_more_joins | over_pace | warm_up | check_failures | ok, ...numbers}].
    pace: dict[str, int | None] = {}
    # How each safe amount moved at the last daily step: {action: {code: start | up | held_risk | not_tested | flood |
    # critical | incident, from, to, used (yesterday)}} (owner, 2026-11-21: the amount is learned per account).
    pace_moves: dict[str, dict[str, Any]] = {}
    today: dict[str, int] = {}  # done in the last 24 hours per action, counted when asked (next to `pace`)
    # ADR-064: sends in the last `1h` / `24h` / `7d` per kind (message, comment, direct, reply) and `all`, counted now,
    # and the service's line before a block for accounts of this age: {"1h" | "24h": {status, line, age}}.
    sent: dict[str, dict[str, int]] = {}
    line: dict[str, dict[str, Any]] = {}
    advice: list[dict[str, Any]] = []
    model: HealthModelOut
