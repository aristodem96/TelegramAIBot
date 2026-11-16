from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class SupportChat(TimestampMixin, Base):
    """The support conversation of one visitor (ADR-052): a logged-in user (`user_id`) or a guest (`guest_key_hash`,
    SHA-256 of the random key kept in the browser). `live`: the visitor asked for a person, the AI is silent."""

    __tablename__ = "support_chats"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    guest_key_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    language: Mapped[str] = mapped_column(String(8), default="uk")
    page: Mapped[str | None] = mapped_column(String(255))  # where the visitor last wrote from
    live: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    live_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_message_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    unread_user: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # support answers not seen yet
    unread_admin: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # live messages not seen yet
    ai_input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    ai_output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class SupportMessage(Base):
    """`sender`: user / ai / admin / system. A system message's `text` is a code the widget translates
    (`live_on`, `live_off`, `ai_limit`, `ai_error`). `tg_message_id`: its copy in the owner's bot chat (replies)."""

    __tablename__ = "support_messages"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("support_chats.id", ondelete="CASCADE"), index=True)
    sender: Mapped[str] = mapped_column(String(8))
    text: Mapped[str] = mapped_column(Text)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    tg_message_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
