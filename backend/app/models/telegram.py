from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import AccountEventType, AccountStatus, ChatType, SpamStatus, str_enum


class TgAccount(TimestampMixin, Base):
    __tablename__ = "tg_accounts"
    __table_args__ = (UniqueConstraint("user_id", "tg_user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)

    tg_user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    phone: Mapped[str | None] = mapped_column(String(32))
    username: Mapped[str | None] = mapped_column(String(64))
    first_name: Mapped[str | None] = mapped_column(String(128))

    is_premium: Mapped[bool] = mapped_column(Boolean, default=False)
    premium_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Own api credentials; NULL -> service defaults. Secrets are Fernet-encrypted (app.core.crypto).
    api_id: Mapped[int | None] = mapped_column(Integer)
    api_hash_enc: Mapped[str | None] = mapped_column(Text)
    session_enc: Mapped[str] = mapped_column(Text)
    proxy_enc: Mapped[str | None] = mapped_column(Text)  # JSON: {type, host, port, username, password, secret}
    # Client identity sent on connect: {device_model, system_version, app_version, lang_code, system_lang_code}.
    # Taken from the session's .json when imported with it; NULL -> Telethon defaults.
    device: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    status: Mapped[AccountStatus] = mapped_column(str_enum(AccountStatus), default=AccountStatus.ACTIVE, index=True)
    paused_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    # Spam block detection (ADR-019): unexplained BadRequests in a row and the last @SpamBot answer.
    bad_request_streak: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    spam_status: Mapped[SpamStatus | None] = mapped_column(str_enum(SpamStatus))
    spam_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    spam_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    chats_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_join_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # pacing of group joins

    chat_links: Mapped[list["AccountChat"]] = relationship(back_populates="account", cascade="all, delete-orphan")


class Chat(TimestampMixin, Base):
    """A Telegram group or channel. Shared between accounts (and users) that are members of it."""

    __tablename__ = "chats"

    id: Mapped[int] = mapped_column(primary_key=True)
    tg_chat_id: Mapped[int] = mapped_column(BigInteger, unique=True)  # marked peer id (-100... for supergroups)
    type: Mapped[ChatType] = mapped_column(str_enum(ChatType))
    title: Mapped[str] = mapped_column(String(255))
    username: Mapped[str | None] = mapped_column(String(64))
    members_count: Mapped[int | None] = mapped_column(Integer)
    slowmode_seconds: Mapped[int] = mapped_column(Integer, default=0)
    default_banned_rights: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # For CHANNEL: marked id of the linked discussion group where comments go; NULL = no comments
    # (channel is used only for idle-time activity, never as a campaign target).
    linked_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    # Reactions allowed in the chat (services/telegram/reactions.py format), refreshed lazily by idle activity.
    available_reactions: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    reactions_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AccountChat(TimestampMixin, Base):
    """Link account <-> group: membership, rights and the per-account sending pool flag."""

    __tablename__ = "account_chats"
    __table_args__ = (UniqueConstraint("account_id", "chat_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"), index=True)
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)

    is_member: Mapped[bool] = mapped_column(Boolean, default=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    # Per-account access hash of a supergroup (needed to build InputPeerChannel); NULL for basic groups.
    access_hash: Mapped[int | None] = mapped_column(BigInteger)
    # Effective send rights for this account: {"send_messages": bool, "send_media": bool, ...}
    rights: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    is_excluded: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    excluded_reason: Mapped[str | None] = mapped_column(Text)
    excluded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    consecutive_errors: Mapped[int] = mapped_column(Integer, default=0)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # for slow mode
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    account: Mapped[TgAccount] = relationship(back_populates="chat_links")
    chat: Mapped[Chat] = relationship()


class AccountEvent(Base):
    __tablename__ = "account_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"), index=True)
    type: Mapped[AccountEventType] = mapped_column(str_enum(AccountEventType))
    data: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
