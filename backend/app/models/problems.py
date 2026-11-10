from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Index, Integer, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import ProblemSeverity, ProblemType, str_enum


class Problem(Base):
    """A thing that needs the user's attention. Opened and closed by the worker's periodic scan (ADR-025):
    `key` identifies the same problem between scans; only one open row per key."""

    __tablename__ = "problems"
    __table_args__ = (
        Index("uq_problems_open_key", "key", unique=True, postgresql_where=text("resolved_at IS NULL")),
        Index("ix_problems_user_open", "user_id", "resolved_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(96))
    type: Mapped[ProblemType] = mapped_column(str_enum(ProblemType))
    severity: Mapped[ProblemSeverity] = mapped_column(str_enum(ProblemSeverity))
    account_id: Mapped[int | None] = mapped_column(Integer)
    chat_id: Mapped[int | None] = mapped_column(Integer)
    campaign_id: Mapped[int | None] = mapped_column(Integer)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # numbers for the text: count, code, title ...
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution: Mapped[str | None] = mapped_column(String(16))  # "auto": the cause is gone
    # The user hid it (owner's decision 2026-11-10): still open and kept by the scan, but not listed or counted.
    # When the cause goes and comes back, a new row is opened and shown again.
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
