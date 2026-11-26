from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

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
    note: Mapped[str | None] = mapped_column(String(500))  # the user's own note about the account (ADR-061)
    # Health rating (ADR-063): the latest one, its change over a week and the biggest reasons (services/health).
    health_rating: Mapped[int | None] = mapped_column(Integer)
    health_trend: Mapped[int | None] = mapped_column(Integer)
    health_reasons: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    health_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    health_pace: Mapped[dict[str, int | None] | None] = mapped_column(JSON)  # safe amount a day per action (stage 3)
    # How the safe amount is learned day by day (owner, 2026-11-21): {"day": ISO date of the last step, "values":
    # {action: float}, "moves": {action: {"code", "from", "to"}}} — see services/health/pace.py `adjust`.
    health_pace_state: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    health_advice: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)  # [{code, ...}], the most urgent first

    is_premium: Mapped[bool] = mapped_column(Boolean, default=False)
    premium_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # ADR-034: when the service saw Premium appear (NULL = unknown, e.g. it was on before) and when it ends (given by
    # the user: Telegram does not tell the date to other clients).
    premium_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    premium_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)

    # Country (ADR-033): of the phone number (ISO code) and where the session logs in from, as Telegram reports it
    # (the country of the proxy / server; the name as Telegram writes it and its ISO code when recognised).
    phone_country: Mapped[str | None] = mapped_column(String(2), index=True)
    login_country: Mapped[str | None] = mapped_column(String(64))
    login_country_code: Mapped[str | None] = mapped_column(String(2))
    login_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Own api credentials; NULL -> service defaults. Secrets are Fernet-encrypted (app.core.crypto).
    api_id: Mapped[int | None] = mapped_column(Integer)
    api_hash_enc: Mapped[str | None] = mapped_column(Text)
    session_enc: Mapped[str] = mapped_column(Text)
    proxy_enc: Mapped[str | None] = mapped_column(Text)  # JSON: {type, host, port, username, password, secret}
    # ADR-043: a second session of the same account (its own auth key), used when the main one dies.
    backup_session_enc: Mapped[str | None] = mapped_column(Text)
    backup_auth_hash: Mapped[int | None] = mapped_column(BigInteger)  # Telegram's hash of that authorization
    backup_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    backup_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    backup_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    backup_error: Mapped[str | None] = mapped_column(String(64))  # why the last attempt failed / the backup was lost
    # ADR-055: the api_id the backup was made with (ours; None = an older backup that copies the main session's app),
    # when the service makes the next attempt (the main session turns a day old / after a failure), and whether this
    # account pays for Premium through the backup (Telegram refused payments to its main session).
    backup_api_id: Mapped[int | None] = mapped_column(Integer)
    backup_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pay_via_backup: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Privacy as last read from Telegram (None = not read yet): who may see the phone number, who may call.
    phone_hidden: Mapped[bool | None] = mapped_column(Boolean)
    calls_blocked: Mapped[bool | None] = mapped_column(Boolean)
    privacy_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Client identity sent on connect: {device_model, system_version, app_version, lang_code, system_lang_code}.
    # Taken from the session's .json when imported with it; NULL -> Telethon defaults.
    device: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # The profile as last read from Telegram (`services/telegram/account_card.py`); NULL = not read yet. The avatar is
    # the small photo (about 160 px) and is loaded only when asked for.
    last_name: Mapped[str | None] = mapped_column(String(128))
    bio: Mapped[str | None] = mapped_column(Text)
    photo_count: Mapped[int | None] = mapped_column(Integer)
    avatar: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    profile_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    status: Mapped[AccountStatus] = mapped_column(str_enum(AccountStatus), default=AccountStatus.ACTIVE, index=True)
    paused_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    # Spam block detection (ADR-019): unexplained BadRequests in a row and the last @SpamBot answer.
    bad_request_streak: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    spam_status: Mapped[SpamStatus | None] = mapped_column(str_enum(SpamStatus))
    spam_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    spam_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Frozen by Telegram (ADR-065): read-only, deleted at `frozen_until` unless an appeal at `freeze_appeal_url` wins.
    # `last_error` is FROZEN while it lasts; `freeze_checked_at` is the last look at Telegram's app config.
    frozen_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    frozen_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    freeze_appeal_url: Mapped[str | None] = mapped_column(String(255))
    freeze_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Own sending limits of the account (messages to groups / comments under posts); NULL = defaults from settings,
    # 0 = no limit.
    # Minimal pause between any two sends of this account (all campaigns), seconds; NULL = campaign / default pause.
    send_interval_seconds: Mapped[int | None] = mapped_column(Integer)
    max_messages_per_hour: Mapped[int | None] = mapped_column(Integer)
    max_messages_per_day: Mapped[int | None] = mapped_column(Integer)
    max_comments_per_hour: Mapped[int | None] = mapped_column(Integer)
    max_comments_per_day: Mapped[int | None] = mapped_column(Integer)
    max_direct_per_hour: Mapped[int | None] = mapped_column(Integer)  # private messages to recipients (ADR-044)
    max_direct_per_day: Mapped[int | None] = mapped_column(Integer)
    # Persona for AI dialogs (ADR-020): {language, style, interests, ...}; generated by AI, editable by the user.
    persona: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # What the AI picked for browsing from the persona's interests (ADR-037): {"basis", "chat_ids", "topics", "at"};
    # "basis" is a hash of the interests and the account's chats, a change of either makes the AI pick again.
    browse_picks: Mapped[dict[str, Any] | None] = mapped_column(JSON)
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
    # Activity check by the user (ADR-039): messages (posts for a channel) in the 24 hours before the check.
    messages_24h: Mapped[int | None] = mapped_column(Integer)
    activity_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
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
    # "Write forbidden" errors in a row (banned / restricted / text forbidden): basis for leaving the chat (ADR-021).
    write_forbidden_errors: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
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


class AccountFolder(Base):
    """A chat folder of an account (Telegram Folders; `is_chatlist` = added by an addlist link) and its chats."""

    __tablename__ = "account_folders"
    __table_args__ = (UniqueConstraint("account_id", "tg_filter_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"), index=True)
    tg_filter_id: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(128))
    emoticon: Mapped[str | None] = mapped_column(String(16))
    is_chatlist: Mapped[bool] = mapped_column(Boolean, default=False)
    chat_ids: Mapped[list[int]] = mapped_column(JSON, default=list)  # Chat.id of synced chats in the folder
    # The folder's share links (t.me/addlist/...) the account made, read at each sync (2026-11-22).
    invite_links: Mapped[list[str] | None] = mapped_column(JSON)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
