from datetime import datetime

from app.models.enums import LimitKind, SubscriptionState
from app.schemas.common import ApiModel


class PlanOut(ApiModel):
    """A tariff; `None` in a limit means unlimited."""

    code: str
    name: str
    price_usdt: float
    period_days: int
    max_accounts: int | None
    max_chats_per_account: int | None
    max_publications_per_day: int | None
    max_ai_generations: int | None
    max_active_campaigns: int | None
    analytics: str


class LimitUsageOut(ApiModel):
    kind: LimitKind
    limit: int | None
    used: int
    over: bool  # used is above the limit (after a downgrade): new things are blocked, existing ones stay


class SubscriptionOut(ApiModel):
    """The current plan, state and how much of each limit is used (ADR-026)."""

    plan: PlanOut
    state: SubscriptionState
    started_at: datetime | None
    active_until: datetime | None
    grace_until: datetime | None
    limits: list[LimitUsageOut]
