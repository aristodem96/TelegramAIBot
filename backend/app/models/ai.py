from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class AiUsage(Base):
    """One AI request: tokens spent by a user (for tariff limits and AI cost analytics)."""

    __tablename__ = "ai_usage"
    __table_args__ = (Index("ix_ai_usage_user_created", "user_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(32))  # generate / edit / ...
    model: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AiTemplate(TimestampMixin, Base):
    """A saved generation task (prompt) with an optional brand description, reusable for posts and campaigns."""

    __tablename__ = "ai_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    task: Mapped[str] = mapped_column(Text)  # what to write: topic, style, tone, length, language, call to action
    brand: Mapped[str | None] = mapped_column(Text)  # about the brand / product / audience (cached context)
    variants: Mapped[int] = mapped_column(Integer, default=3)
    with_media: Mapped[bool] = mapped_column(Boolean, default=False)  # posts will get media: caption length limit
    # Let the AI use the user's Premium emoji (collected from their posts, ADR-014).
    premium_emoji: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
