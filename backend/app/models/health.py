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
