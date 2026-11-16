"""Tracked links for the project's own advertising (owner, admin area): where visitors come from and what they do."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class TrackedLink(TimestampMixin, Base):
    """`/r/<code>` records the visit and sends the visitor to `target` (a path of this site)."""

    __tablename__ = "tracked_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True)
    name: Mapped[str] = mapped_column(String(120))  # "Telegram channel X, post of 12 Nov": what the owner sees
    target: Mapped[str] = mapped_column(String(200), default="/")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_by: Mapped[int | None] = mapped_column(Integer)  # the admin; no foreign key: users point back at links
    # What the placement cost (ADR-054): the price of the post / ad, in UAH or USD; empty = free or unknown.
    cost: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    cost_currency: Mapped[str] = mapped_column(String(3), default="UAH", server_default="UAH")


class LinkVisit(Base):
    """One visit. No IP address and no raw identifiers are kept: `visitor` is a keyed hash, enough to count unique
    visitors, not to find a person."""

    __tablename__ = "link_visits"
    __table_args__ = (Index("ix_link_visits_link_time", "link_id", "visited_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    link_id: Mapped[int] = mapped_column(ForeignKey("tracked_links.id", ondelete="CASCADE"))
    visited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    visitor: Mapped[str] = mapped_column(String(32))
    is_bot: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")  # link previews, crawlers
    device: Mapped[str] = mapped_column(String(16), default="other")  # mobile / tablet / desktop / other
    browser: Mapped[str] = mapped_column(String(24), default="other")
    os: Mapped[str] = mapped_column(String(24), default="other")
    language: Mapped[str | None] = mapped_column(String(8))
    country: Mapped[str | None] = mapped_column(String(2))  # only when the proxy tells it (CF-IPCountry)
    referrer: Mapped[str | None] = mapped_column(String(120))  # the site the visitor came from, host only
    user_agent: Mapped[str | None] = mapped_column(String(255))
    new_visitor: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true"
    )  # first visit of this visitor
