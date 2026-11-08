from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import StopWordKind, str_enum


class ServiceSetting(Base):
    """A setting the owner changes in the admin area without a deploy (ADR-027): announcement, maintenance mode."""

    __tablename__ = "service_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class StopWord(Base):
    """A word, phrase or domain no post may contain (ADR-027): such a post is not saved and is not sent."""

    __tablename__ = "stop_words"
    __table_args__ = (UniqueConstraint("kind", "pattern"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[StopWordKind] = mapped_column(str_enum(StopWordKind))
    pattern: Mapped[str] = mapped_column(String(255))  # normalised: lower case, one space between words
    note: Mapped[str | None] = mapped_column(String(255))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
