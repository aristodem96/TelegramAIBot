from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class Plan(TimestampMixin, Base):
    """A tariff (ADR-012). Limits are columns, `None` = unlimited; prices and limits are edited in the table."""

    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)  # start / pro / business
    name: Mapped[str] = mapped_column(String(64))
    price_usdt: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    period_days: Mapped[int] = mapped_column(Integer, default=30)
    max_accounts: Mapped[int | None] = mapped_column(Integer)
    max_chats_per_account: Mapped[int | None] = mapped_column(Integer)
    max_publications_per_day: Mapped[int | None] = mapped_column(Integer)
    max_ai_generations: Mapped[int | None] = mapped_column(Integer)  # per 30 days
    max_active_campaigns: Mapped[int | None] = mapped_column(Integer)
    analytics: Mapped[str] = mapped_column(String(16), default="basic")  # basic / full / full_export
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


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
