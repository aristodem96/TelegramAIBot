"""Bulk profile editing of accounts (docs/modules/accounts.md, "Масове редагування профілів"):
a batch = one change for several accounts, previewed and edited before it is applied, with history and rollback."""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import ProfileBatchStatus, ProfileItemStatus, str_enum


class ProfileBatch(TimestampMixin, Base):
    __tablename__ = "profile_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    status: Mapped[ProfileBatchStatus] = mapped_column(str_enum(ProfileBatchStatus), default=ProfileBatchStatus.DRAFT)
    note: Mapped[str | None] = mapped_column(String(255))
    # Rollback batches point to the batch they revert.
    reverts_batch_id: Mapped[int | None] = mapped_column(ForeignKey("profile_batches.id", ondelete="SET NULL"))

    items: Mapped[list["ProfileItem"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", order_by="ProfileItem.id", lazy="selectin"
    )


class ProfileItem(TimestampMixin, Base):
    """New profile values of one account. NULL field = keep as is; "" for last name / bio / username = clear it."""

    __tablename__ = "profile_items"
    __table_args__ = (Index("ix_profile_items_status_scheduled", "status", "scheduled_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("profile_batches.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"), index=True)
    status: Mapped[ProfileItemStatus] = mapped_column(str_enum(ProfileItemStatus), default=ProfileItemStatus.DRAFT)

    first_name: Mapped[str | None] = mapped_column(String(64))
    last_name: Mapped[str | None] = mapped_column(String(64))
    bio: Mapped[str | None] = mapped_column(String(140))
    username: Mapped[str | None] = mapped_column(String(32))
    avatar_media_id: Mapped[int | None] = mapped_column(ForeignKey("media_files.id", ondelete="SET NULL"))
    # Rollback: delete this photo (uploaded by the reverted batch) so the previous one is the main photo again.
    remove_photo_id: Mapped[int | None] = mapped_column(BigInteger)

    # Snapshot before applying (for the history and rollback) and the result.
    old_first_name: Mapped[str | None] = mapped_column(String(64))
    old_last_name: Mapped[str | None] = mapped_column(String(64))
    old_bio: Mapped[str | None] = mapped_column(String(140))
    old_username: Mapped[str | None] = mapped_column(String(32))
    new_photo_id: Mapped[int | None] = mapped_column(BigInteger)  # photo uploaded by this item
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_text: Mapped[str | None] = mapped_column(Text)

    batch: Mapped[ProfileBatch] = relationship(back_populates="items")
