"""The catalog of groups, channels and chat folders kept by the administration (ADR-031)."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.models.enums import CatalogKind, str_enum


class CatalogEntry(TimestampMixin, Base):
    __tablename__ = "catalog_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[CatalogKind] = mapped_column(str_enum(CatalogKind))
    link: Mapped[str] = mapped_column(String(255), unique=True)  # normalized JoinLink; never sent to users
    title: Mapped[str] = mapped_column(String(255), default="")
    description: Mapped[str | None] = mapped_column(Text)
    topic: Mapped[str | None] = mapped_column(String(64), index=True)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    members_count: Mapped[int | None] = mapped_column(Integer)
    tg_chat_id: Mapped[int | None] = mapped_column(BigInteger, index=True)  # group / channel (marked id)
    chats: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # folder: [{tg_chat_id, title}]
    request_needed: Mapped[bool] = mapped_column(Boolean, default=False)  # joining waits for an admin's approval
    published: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    needs_check: Mapped[bool] = mapped_column(Boolean, default=False)  # the link failed (check or a user's join)
    check_error: Mapped[str | None] = mapped_column(String(64))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
