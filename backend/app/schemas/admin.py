from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from app.models.enums import LimitKind, Restriction, StopWordKind, SubscriptionState, UserRole, UserStatus
from app.schemas.billing import PaymentOut, SubscriptionOut
from app.schemas.common import ApiModel


class AuditOut(ApiModel):
    """One entry of the audit log: who did what to which object."""

    id: int
    created_at: datetime
    actor_id: int | None
    actor_email: str | None
    actor_username: str | None = None  # Telegram username: users registered through Telegram have no e-mail
    action: str
    target_type: str | None
    target_id: int | None
    data: dict[str, Any] | None
    ip: str | None


class AuditActor(ApiModel):
    """A user who has entries in the audit log (the filter of the log)."""

    id: int
    email: str | None
    username: str | None
    entries: int
    last_at: datetime


class AdminUserRow(ApiModel):
    """A user in the admin list."""

    id: int
    email: str | None
    username: str | None
    role: UserRole
    status: UserStatus
    created_at: datetime
    last_login_at: datetime | None
    plan_code: str | None
    plan_state: SubscriptionState
    active_until: datetime | None
    accounts: int
    active_campaigns: int
    sent_7d: int
    failed_7d: int
    has_note: bool
    restricted: bool  # own limits or forbidden features are set


class UserCounts(ApiModel):
    accounts: int
    posts: int
    campaigns: int
    active_campaigns: int
    publications: int
    ai_requests: int


class AdminUserDetail(AdminUserRow):
    """The card of a user: profile, subscription with usage, own limits, payments, recent audit entries."""

    tg_user_id: int | None
    timezone: str
    blocked_reason: str | None
    admin_note: str | None
    limit_overrides: dict[str, int | None]
    restrictions: list[Restriction]
    subscription: SubscriptionOut
    counts: UserCounts
    payments: list[PaymentOut]
    audit: list[AuditOut]
    signup_source: dict[str, Any] | None = None  # the last touch before registering (ADR-054)
    first_source: dict[str, Any] | None = None
    signup_link: str | None = None  # the name of the tracked link that got the credit


class BlockIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500, description="Shown to the user; written to the audit log")


class RestrictionsIn(BaseModel):
    """Replaces the user's own limits and forbidden features; empty = none. A limit of `null` means unlimited."""

    limit_overrides: dict[LimitKind, Annotated[int, Field(ge=0, le=1_000_000)] | None] = Field(default_factory=dict)
    restrictions: list[Restriction] = Field(default_factory=list)


class GrantIn(BaseModel):
    plan_code: str = Field(min_length=1, max_length=32)
    days: int = Field(ge=1, le=3650)


class RoleIn(BaseModel):
    role: UserRole


class NoteIn(BaseModel):
    note: str | None = Field(default=None, max_length=4000)


class PasswordResetOut(BaseModel):
    temporary_password: str = Field(description="Shown once: give it to the user, who changes it after logging in")


class StoppedOut(BaseModel):
    stopped: int


# ---- service settings and plans (7.3) ----


class LocalizedText(BaseModel):
    """A text in each interface language; the panel shows the user's language and falls back to any that is filled."""

    uk: str = Field(default="", max_length=1000)
    en: str = Field(default="", max_length=1000)
    ru: str = Field(default="", max_length=1000)

    def filled(self) -> bool:
        return any(v.strip() for v in (self.uk, self.en, self.ru))


class AnnouncementIn(BaseModel):
    enabled: bool
    level: Literal["info", "warning"] = "info"
    text: LocalizedText = Field(default_factory=LocalizedText)


class MaintenanceIn(BaseModel):
    enabled: bool
    text: LocalizedText = Field(default_factory=LocalizedText, description="Shown to users while the mode is on")


class AnnouncementOut(AnnouncementIn):
    pass


class MaintenanceOut(MaintenanceIn):
    pass


class AccountLimits(BaseModel):
    """Per-account limits of sending, interaction and auto-replies (owner decisions 2026-11-10, 2026-11-11); null =
    back to the default. Sending limits are the defaults: an account's own values (accounts page) win."""

    tg_max_messages_per_hour: int | None = Field(default=None, ge=0, le=100_000)
    tg_max_messages_per_day: int | None = Field(default=None, ge=0, le=100_000)
    tg_max_comments_per_hour: int | None = Field(default=None, ge=0, le=100_000)
    tg_max_comments_per_day: int | None = Field(default=None, ge=0, le=100_000)
    tg_max_direct_per_hour: int | None = Field(default=None, ge=0, le=100_000)
    tg_max_direct_per_day: int | None = Field(default=None, ge=0, le=100_000)
    interaction_max_messages_per_hour: int | None = Field(default=None, ge=0, le=100_000)
    interaction_max_messages_per_day: int | None = Field(default=None, ge=0, le=100_000)
    interaction_max_new_dialogs_per_day: int | None = Field(default=None, ge=0, le=100_000)
    interaction_max_active_dialogs: int | None = Field(default=None, ge=1, le=100_000)
    interaction_max_messages_per_group_day: int | None = Field(default=None, ge=0, le=100_000, description="Per group")
    auto_reply_max_per_hour: int | None = Field(default=None, ge=0, le=100_000)
    auto_reply_max_per_day: int | None = Field(default=None, ge=0, le=100_000)


class AccountLimitsOut(BaseModel):
    values: dict[str, int]  # in force now
    defaults: dict[str, int]  # from the server settings (`.env`), used where the owner set nothing
    overridden: list[str]  # fields the owner set in the admin area


class SettingsOut(BaseModel):
    announcement: AnnouncementOut
    maintenance: MaintenanceOut
    limits: AccountLimitsOut


class ServiceStatusOut(BaseModel):
    """What every logged-in user's panel shows at the top: the announcement and the maintenance notice, if any."""

    announcement: AnnouncementIn | None
    maintenance: MaintenanceIn | None


class PlanTermIn(BaseModel):
    """Another term of a plan (ADR-058): days and prices; card prices empty = not sold by card for this term."""

    days: int = Field(ge=1, le=3650)
    price_usdt: float = Field(gt=0, le=100_000)
    price_uah: float | None = Field(default=None, gt=0, le=10_000_000)
    price_rub: float | None = Field(default=None, gt=0, le=10_000_000)


class AdminPlanOut(ApiModel):
    """A plan with what the owner can change; `users` is how many users have it now."""

    code: str
    name: str
    price_usdt: float
    price_uah: float | None = None  # card price through Payou, fee included (ADR-057); None = not sold in UAH
    price_rub: float | None = None
    period_days: int
    max_accounts: int | None
    max_chats_per_account: int | None
    max_publications_per_day: int | None
    max_ai_generations: int | None
    max_active_campaigns: int | None
    max_searches_per_day: int | None
    max_search_results: int | None
    max_direct_per_day: int | None
    analytics: Literal["basic", "full", "full_export"]
    sort_order: int
    catalog: bool
    is_active: bool
    users: int
    terms: list[PlanTermIn] = []  # other terms besides the base period, the shortest first (ADR-058)


class PlanUpdate(BaseModel):
    """Only the sent fields change. A limit of `null` means unlimited; a field left out stays as it is."""

    name: str | None = Field(default=None, min_length=1, max_length=64)
    price_usdt: float | None = Field(default=None, gt=0, le=100_000)
    price_uah: float | None = Field(default=None, gt=0, le=10_000_000)  # null = not sold by card in UAH
    price_rub: float | None = Field(default=None, gt=0, le=10_000_000)
    period_days: int | None = Field(default=None, ge=1, le=3650)
    max_accounts: int | None = Field(default=None, ge=0, le=1_000_000)
    max_chats_per_account: int | None = Field(default=None, ge=0, le=1_000_000)
    max_publications_per_day: int | None = Field(default=None, ge=0, le=10_000_000)
    max_ai_generations: int | None = Field(default=None, ge=0, le=10_000_000)
    max_active_campaigns: int | None = Field(default=None, ge=0, le=1_000_000)
    max_searches_per_day: int | None = Field(default=None, ge=0, le=1_000_000)
    max_search_results: int | None = Field(default=None, ge=0, le=100_000)
    max_direct_per_day: int | None = Field(default=None, ge=0, le=1_000_000)
    analytics: Literal["basic", "full", "full_export"] | None = None
    catalog: bool | None = None
    sort_order: int | None = Field(default=None, ge=0, le=1000)
    is_active: bool | None = None
    # Other terms (ADR-058): the sent list replaces them all (one left out is not sold any more); null — unchanged.
    terms: list[PlanTermIn] | None = Field(default=None, max_length=10)


# ---- stop words (7.4) ----


class StopWordOut(ApiModel):
    id: int
    kind: StopWordKind
    pattern: str
    note: str | None
    created_by: int | None
    created_by_email: str | None
    created_at: datetime


class StopWordIn(BaseModel):
    kind: StopWordKind
    pattern: str = Field(min_length=1, max_length=255, description="A word, a phrase or a domain; stored in lower case")
    note: str | None = Field(default=None, max_length=255)


class StopWordTestIn(BaseModel):
    html: str = Field(max_length=20000, description="Telegram-HTML of a text to check against the list")


class StopWordHit(BaseModel):
    kind: StopWordKind
    pattern: str


class StopWordTestOut(BaseModel):
    hit: StopWordHit | None
