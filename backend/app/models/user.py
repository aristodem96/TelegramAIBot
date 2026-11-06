from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.models.enums import UserRole, UserStatus, str_enum


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str | None] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    tg_user_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)  # Telegram Login Widget
    username: Mapped[str | None] = mapped_column(String(64))

    role: Mapped[UserRole] = mapped_column(str_enum(UserRole), default=UserRole.USER)
    status: Mapped[UserStatus] = mapped_column(str_enum(UserStatus), default=UserStatus.ACTIVE)
    blocked_reason: Mapped[str | None] = mapped_column(Text)
    admin_note: Mapped[str | None] = mapped_column(Text)

    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    # Leave chats automatically after repeated "write forbidden" errors (ADR-021); off by default.
    auto_leave_forbidden_chats: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    terms_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
