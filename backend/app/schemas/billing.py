from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.enums import LimitKind, PaymentStatus, SubscriptionState
from app.schemas.common import ApiModel


class PayMethodOut(ApiModel):
    """A way to pay for a plan by card through Payou (ADR-057): the Payou system and the price in its currency."""

    code: str  # Payou system, e.g. Insi_MoneyUAH / card_ru_rand_card
    currency: str  # UAH / RUB
    amount: float


class PlanOut(ApiModel):
    """A tariff; `None` in a limit means unlimited. `card_methods` — ways to pay by card (empty when not offered)."""

    code: str
    name: str
    price_usdt: float
    price_uah: float | None = None
    price_rub: float | None = None
    card_methods: list[PayMethodOut] = []
    period_days: int
    max_accounts: int | None
    max_chats_per_account: int | None
    max_publications_per_day: int | None
    max_ai_generations: int | None
    max_active_campaigns: int | None
    max_searches_per_day: int | None = None  # topic group search (ADR-042)
    max_direct_per_day: int | None = None  # private messages a day (ADR-044)
    max_search_results: int | None = None
    analytics: str
    catalog: bool = False  # the catalog of groups and folders (ADR-031)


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
    # What the panel may offer in the analytics now (ADR-028): the plan's level, or everything when billing is off.
    analytics_level: Literal["basic", "full", "full_export"]
    catalog: bool = False  # the plan opens the catalog of groups and folders (ADR-031); true when not enforced


class CheckoutIn(BaseModel):
    plan_code: str = Field(min_length=1, max_length=32, description="start / pro / business")
    method: str = Field(
        default="cryptobot",
        min_length=1,
        max_length=32,
        description="`cryptobot` (USDT) or a Payou system from the plan's `card_methods`",
    )


class PaymentOut(ApiModel):
    """An invoice. Open `pay_url` to pay (@CryptoBot or the Payou page); the status changes to `paid` once the
    payment is confirmed."""

    id: int
    plan_code: str
    plan_name: str
    amount: float
    currency: str
    provider: str = "cryptobot"  # cryptobot / payou
    method: str | None = None  # Payou system
    status: PaymentStatus
    pay_url: str | None
    expires_at: datetime | None
    paid_at: datetime | None
    applied_until: datetime | None  # the subscription end after this payment
    credited_days: float | None  # days added for the unused rest of the previous plan
    created_at: datetime
