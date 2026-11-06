from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import ImportItemStatus, str_enum


class AccountImportBatch(TimestampMixin, Base):
    """A bulk import of `.session` files (with optional `.json`) from the panel; the worker connects them one by one."""

    __tablename__ = "account_import_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # Options for the whole batch; secrets are Fernet-encrypted like on the account itself.
    api_id: Mapped[int | None] = mapped_column(Integer)
    api_hash_enc: Mapped[str | None] = mapped_column(Text)
    proxy_enc: Mapped[str | None] = mapped_column(Text)

    items: Mapped[list["AccountImportItem"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", order_by="AccountImportItem.id", lazy="selectin"
    )


class AccountImportItem(TimestampMixin, Base):
    """One `.session` of a batch. The uploaded session is kept encrypted only until it is processed, then erased."""

    __tablename__ = "account_import_items"
    __table_args__ = (Index("ix_account_import_items_status_created", "status", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("account_import_batches.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    has_json: Mapped[bool] = mapped_column(default=False)
    session_enc: Mapped[str | None] = mapped_column(Text)  # StringSession (already converted from the .session file)
    json_enc: Mapped[str | None] = mapped_column(Text)  # the .json text
    status: Mapped[ImportItemStatus] = mapped_column(str_enum(ImportItemStatus), default=ImportItemStatus.PENDING)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("tg_accounts.id", ondelete="SET NULL"))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_text: Mapped[str | None] = mapped_column(Text)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    batch: Mapped[AccountImportBatch] = relationship(back_populates="items")
