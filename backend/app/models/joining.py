from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import JoinItemStatus, JoinTaskStatus, str_enum


class JoinTask(TimestampMixin, Base):
    """Bulk join: accounts x links (groups, channels, chat folders), executed by the worker."""

    __tablename__ = "join_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    status: Mapped[JoinTaskStatus] = mapped_column(str_enum(JoinTaskStatus), default=JoinTaskStatus.ACTIVE)
    links: Mapped[list[str]] = mapped_column(JSON, default=list)
    # Chat folders: join only these chats (marked tg ids); NULL -> all chats of the folder.
    chat_filter: Mapped[list[int] | None] = mapped_column(JSON)
    interval_seconds: Mapped[int] = mapped_column(Integer)
    # Catalog joins (ADR-031): link -> entry title; the user sees the title, never the link.
    hidden_links: Mapped[dict[str, str] | None] = mapped_column(JSON)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    items: Mapped[list["JoinItem"]] = relationship(back_populates="task", cascade="all, delete-orphan")


class JoinItem(TimestampMixin, Base):
    """One account joining one link."""

    __tablename__ = "join_items"
    __table_args__ = (Index("ix_join_items_status_scheduled", "status", "scheduled_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("join_tasks.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"), index=True)
    link: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(16))  # LinkKind
    catalog_entry_id: Mapped[int | None] = mapped_column(ForeignKey("catalog_entries.id", ondelete="SET NULL"))

    status: Mapped[JoinItemStatus] = mapped_column(str_enum(JoinItemStatus), default=JoinItemStatus.PENDING)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    title: Mapped[str | None] = mapped_column(String(255))
    joined_count: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_text: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    task: Mapped[JoinTask] = relationship(back_populates="items")
