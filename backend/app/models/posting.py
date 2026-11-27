from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.models.enums import PostReview, PostSource, PublicationStatus, str_enum


class Post(TimestampMixin, Base):
    __tablename__ = "posts"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str | None] = mapped_column(String(255))

    # Internal format: plain text + Telegram entities (offsets in UTF-16 code units), see docs/modules/posting.md
    text: Mapped[str] = mapped_column(Text, default="")
    entities: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    media: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)

    has_premium_content: Mapped[bool] = mapped_column(Boolean, default=False)
    # If the sending account has no Premium: replace custom emoji with their plain fallback instead of failing.
    premium_fallback: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[PostSource] = mapped_column(str_enum(PostSource), default=PostSource.EDITOR)
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False)  # blocked by moderation
    blocked_reason: Mapped[str | None] = mapped_column(String(500))  # shown to the owner of the post
    blocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # AI posts generated for a campaign (ADR-015): review state and when the post was used by a run (once).
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"), index=True)
    review_status: Mapped[PostReview | None] = mapped_column(str_enum(PostReview))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Publication(TimestampMixin, Base):
    __tablename__ = "publications"
    __table_args__ = (
        Index("ix_publications_user_created", "user_id", "created_at"),
        Index("ix_publications_account_created", "account_id", "created_at"),
        Index("ix_publications_status_scheduled", "status", "scheduled_at"),
        # Analytics and history filter by the planned time inside one user / account (docs/modules/analytics.md).
        Index("ix_publications_user_scheduled", "user_id", "scheduled_at"),
        Index("ix_publications_account_scheduled", "account_id", "scheduled_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"))
    chat_id: Mapped[int] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"), index=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"), index=True)
    reply_to_post_id: Mapped[int | None] = mapped_column(BigInteger)  # channel post id for comments
    # A channel comment of a range: the position of its post (1 = latest); NULL = the campaign's / channel's offset.
    comment_offset: Mapped[int | None] = mapped_column(Integer)

    status: Mapped[PublicationStatus] = mapped_column(str_enum(PublicationStatus), default=PublicationStatus.PENDING)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    # Set right before the request goes to Telegram, cleared once the answer is known: still set on the next attempt =
    # that attempt was cut off and the post may be in the chat already (ADR-067).
    send_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tg_message_id: Mapped[int | None] = mapped_column(BigInteger)
    error_code: Mapped[str | None] = mapped_column(String(64), index=True)
    error_text: Mapped[str | None] = mapped_column(Text)
