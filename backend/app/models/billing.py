from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.models.enums import PaymentStatus, str_enum


class Plan(TimestampMixin, Base):
    """A tariff (ADR-012). Limits are columns, `None` = unlimited; prices and limits are edited in the table."""

    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)  # start / pro / business
    name: Mapped[str] = mapped_column(String(64))
    price_usdt: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    # Card prices through Payou (ADR-057), Payou's fee included; empty = not sold in that currency.
    price_uah: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    price_rub: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    period_days: Mapped[int] = mapped_column(Integer, default=30)
    max_accounts: Mapped[int | None] = mapped_column(Integer)
    max_chats_per_account: Mapped[int | None] = mapped_column(Integer)
    max_publications_per_day: Mapped[int | None] = mapped_column(Integer)
    max_ai_generations: Mapped[int | None] = mapped_column(Integer)  # per 30 days
    max_active_campaigns: Mapped[int | None] = mapped_column(Integer)
    max_direct_per_day: Mapped[int | None] = mapped_column(Integer)  # private messages a day, all accounts (ADR-044)
    max_searches_per_day: Mapped[int | None] = mapped_column(Integer)  # topic group searches, ADR-042
    max_search_results: Mapped[int | None] = mapped_column(Integer)  # groups shown in one search, ADR-042
    analytics: Mapped[str] = mapped_column(String(16), default="basic")  # basic / full / full_export
    catalog: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")  # ADR-031
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class PlanTerm(TimestampMixin, Base):
    """Another term the plan is sold for besides its base period (ADR-058): 7 days, a year. Prices as in `Plan`."""

    __tablename__ = "plan_terms"
    __table_args__ = (UniqueConstraint("plan_id", "days", name="uq_plan_terms_plan_days"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id", ondelete="CASCADE"), index=True)
    days: Mapped[int] = mapped_column(Integer)
    price_usdt: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    price_uah: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    price_rub: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))


class Subscription(TimestampMixin, Base):
    """The user's current plan and when it ends; one row per user. The state (trial / active / grace / expired) is
    derived from `active_until` (services/billing/subscription.py)."""

    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    active_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    is_trial: Mapped[bool] = mapped_column(Boolean, default=False)
    # What a day of the paid period cost, USDT (ADR-058): the rest of the period is converted by it on a plan change.
    # None (a granted plan, the trial) = the plan's base price per day.
    day_value_usdt: Mapped[float | None] = mapped_column(Numeric(10, 4))


class Payment(TimestampMixin, Base):
    """One invoice for a plan: a CryptoBot invoice (USDT) or a Payou order (UAH / RUB by card, ADR-057). Paid exactly
    once: the row is locked while the subscription is extended."""

    __tablename__ = "payments"
    __table_args__ = (
        Index("ix_payments_user_created", "user_id", "created_at"),
        Index("ix_payments_status", "status"),
        Index("ix_payments_provider_status", "provider", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"))
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))  # the plan price at the moment of the invoice
    currency: Mapped[str] = mapped_column(String(8), default="USDT")
    # The plan's USDT price at the moment of the invoice: revenue in the admin area is counted in it.
    amount_usdt: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    provider: Mapped[str] = mapped_column(String(16), default="cryptobot", server_default="cryptobot")
    method: Mapped[str | None] = mapped_column(String(32))  # Payou payment system code
    days: Mapped[int | None] = mapped_column(Integer)  # the term bought (ADR-058); None (older rows) = the plan period
    external_id: Mapped[str | None] = mapped_column(String(64))  # Payou `intid`
    status: Mapped[PaymentStatus] = mapped_column(str_enum(PaymentStatus), default=PaymentStatus.PENDING)
    invoice_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)  # Crypto Pay invoice
    pay_url: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # What paying did (filled when paid): the subscription end and the days added on top of the plan period.
    applied_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    credited_days: Mapped[float | None] = mapped_column(Numeric(8, 2))
    raw: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # the invoice as the API last returned it
