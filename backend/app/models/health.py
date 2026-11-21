from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AccountHealthDay(Base):
    """One day of an account for the health rating (ADR-063): its numbers that day, the risk the model gave, and,
    7 days later, whether a serious incident came (the label the model learns from). Only numbers: nothing personal."""

    __tablename__ = "account_health_days"
    __table_args__ = (UniqueConstraint("account_id", "day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)  # UTC day of the snapshot; the latest one of the day is kept
    features: Mapped[dict[str, float]] = mapped_column(JSON)
    risk: Mapped[float] = mapped_column(Float)  # 0-1: a serious incident within the next 7 days
    rating: Mapped[int] = mapped_column(Integer)  # 0-100 = 100 * (1 - risk)
    model_version: Mapped[str] = mapped_column(String(32))
    label: Mapped[bool | None] = mapped_column(Boolean)  # set 7 days later: an incident came / not
    labeled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reasons: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)  # the biggest contributions, for the panel


class HealthModel(Base):
    """A version of the health model (ADR-063): weights learned from the labelled snapshots, how well it predicted the
    newest days it did not see, and the model it was compared with. Only one is active; failed attempts are kept too."""

    __tablename__ = "health_models"

    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[str] = mapped_column(String(32), unique=True)
    bias: Mapped[float] = mapped_column(Float)
    weights: Mapped[dict[str, float]] = mapped_column(JSON)
    active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    trained_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    samples: Mapped[int] = mapped_column(Integer)  # labelled snapshots it learned from
    positives: Mapped[int] = mapped_column(Integer)  # ... of them with an incident
    test_samples: Mapped[int] = mapped_column(Integer)  # the newest days kept aside to check it
    test_positives: Mapped[int] = mapped_column(Integer)
    auc: Mapped[float | None] = mapped_column(Float)  # how well it ranks risky above safe (0.5 = a coin, 1 = perfect)
    brier: Mapped[float | None] = mapped_column(Float)  # mean squared error of the risk (lower is better)
    compared_version: Mapped[str | None] = mapped_column(String(32))  # the model in use when it was trained
    compared_auc: Mapped[float | None] = mapped_column(Float)
    compared_brier: Mapped[float | None] = mapped_column(Float)
    # Why it was or was not made active: ACTIVE / NOT_BETTER / FEW_TEST_INCIDENTS / NOTHING_TO_LEARN.
    note: Mapped[str | None] = mapped_column(String(200))
