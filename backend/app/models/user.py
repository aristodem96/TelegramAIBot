from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.models.enums import UserRole, UserStatus, str_enum


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str | None] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    tg_user_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)  # Telegram Login Widget
    google_sub: Mapped[str | None] = mapped_column(String(255), unique=True)  # Google account id (ADR-059)
    username: Mapped[str | None] = mapped_column(String(64))

    role: Mapped[UserRole] = mapped_column(str_enum(UserRole), default=UserRole.USER)
    status: Mapped[UserStatus] = mapped_column(str_enum(UserStatus), default=UserStatus.ACTIVE)
    blocked_reason: Mapped[str | None] = mapped_column(Text)
    admin_note: Mapped[str | None] = mapped_column(Text)
    # Set by admins (ADR-027): own plan limits {limit kind: number | null = unlimited}, forbidden features ["ai", ...].
    limit_overrides: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    restrictions: Mapped[list[str] | None] = mapped_column(JSON)

    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    # Leave chats automatically after repeated "write forbidden" errors (ADR-021); off by default.
    auto_leave_forbidden_chats: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    terms_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the e-mail was confirmed (ADR-053): set by the code from the letter, by the CLI, and for users from before
    # ADR-053. Empty = a registration waiting for the code (Telegram-login users have no e-mail at all).
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The tracked link the user came from when registering (the owner's ad statistics, admin area).
    signup_link_id: Mapped[int | None] = mapped_column(ForeignKey("tracked_links.id", ondelete="SET NULL"), index=True)
    # Where the user came from (ADR-054), as the browser saw it: the last touch before registering (it gets the credit)
    # and the first one. {kind: link|utm|search|referral|direct, ref?, source?, medium?, campaign?, content?, term?,
    # referrer?, landing?, at?}
    signup_source: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    first_source: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    @property
    def telegram_linked(self) -> bool:
        return self.tg_user_id is not None

    @property
    def google_linked(self) -> bool:
        return self.google_sub is not None

    @property
    def email_login(self) -> bool:
        """Can log in with an e-mail and a password (a user who registered through Telegram cannot, yet)."""
        return bool(self.email and self.password_hash)


class RefreshToken(Base):
    """A login session of the panel. Only the SHA-256 of the token is stored; every refresh replaces the token
    (rotation) and a reused old token revokes the whole family (theft signal). See services/auth.py."""

    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    family_id: Mapped[str] = mapped_column(String(32), index=True)  # all tokens of one login
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    ip: Mapped[str | None] = mapped_column(String(45))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
