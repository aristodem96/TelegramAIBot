"""Auto-replies of accounts (ADR-038, docs/modules/auto-reply.md): templates the user keeps in their own section and
picks in a campaign; the journal of answered people, one reply per person and account."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.models.enums import AutoReplyMode, AutoReplyStatus, str_enum


class AutoReplyTemplate(TimestampMixin, Base):
    __tablename__ = "auto_reply_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    mode: Mapped[AutoReplyMode] = mapped_column(str_enum(AutoReplyMode), default=AutoReplyMode.TEXT)
    post_ids: Mapped[list[int]] = mapped_column(JSON, default=list)  # text mode: one of them, at random
    instruction: Mapped[str | None] = mapped_column(Text)  # AI mode: what to answer, where to lead the person
    about: Mapped[str | None] = mapped_column(Text)  # AI mode: the product / offer the answers rely on
    delay_min_seconds: Mapped[int] = mapped_column(Integer, default=60)  # after the person's message
    delay_max_seconds: Mapped[int] = mapped_column(Integer, default=240)
    skip_contacts: Mapped[bool] = mapped_column(
        Boolean, default=True
    )  # people in the account's contacts are not answered


class AutoReply(Base):
    """One answered person of one account (sent, failed or skipped): the account never answers them again."""

    __tablename__ = "auto_replies"
    __table_args__ = (
        UniqueConstraint("account_id", "peer_tg_id"),
        Index("ix_auto_replies_user_created", "user_id", "created_at"),
        Index("ix_auto_replies_account_created", "account_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"))
    template_id: Mapped[int | None] = mapped_column(ForeignKey("auto_reply_templates.id", ondelete="SET NULL"))
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"))
    peer_tg_id: Mapped[int] = mapped_column(BigInteger)
    peer_name: Mapped[str | None] = mapped_column(String(255))
    peer_username: Mapped[str | None] = mapped_column(String(64))
    incoming_text: Mapped[str | None] = mapped_column(Text)  # what the person wrote (the last messages, shortened)
    reply_text: Mapped[str | None] = mapped_column(Text)
    status: Mapped[AutoReplyStatus] = mapped_column(str_enum(AutoReplyStatus))
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
