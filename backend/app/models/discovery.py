"""Topic group search and the collections built from the chosen groups (ADR-042)."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.models.enums import CollectionStatus, DiscoveryMode, DiscoveryStatus, str_enum


class DiscoverySearch(TimestampMixin, Base):
    """One search by topic, run by the worker with one account of the user."""

    __tablename__ = "discovery_searches"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"))
    topic: Mapped[str] = mapped_column(String(200))
    min_members: Mapped[int] = mapped_column(Integer, default=0)
    mode: Mapped[DiscoveryMode] = mapped_column(str_enum(DiscoveryMode), default=DiscoveryMode.BROAD)
    # What is searched (ADR-062): "chats" (groups) or "channels" (channels with comments under their posts).
    kind: Mapped[str] = mapped_column(String(16), default="chats", server_default="chats")
    use_cache: Mapped[bool] = mapped_column(Boolean, default=True)  # false = a fresh search: the cache is not read
    results_limit: Mapped[int | None] = mapped_column(Integer)  # groups shown at most (the plan's; None = unlimited)
    status: Mapped[DiscoveryStatus] = mapped_column(str_enum(DiscoveryStatus), default=DiscoveryStatus.QUEUED)
    stage: Mapped[str] = mapped_column(String(24), default="queued")  # queued / keywords / search / measure / done
    progress_done: Mapped[int] = mapped_column(Integer, default=0)
    progress_total: Mapped[int] = mapped_column(Integer, default=0)
    language: Mapped[str | None] = mapped_column(String(16))  # language of the topic, as the AI named it
    queries: Mapped[list[str]] = mapped_column(JSON, default=list)
    found_total: Mapped[int] = mapped_column(Integer, default=0)  # public groups found before the plan's cut
    # Not shown (ADR-060): public supergroups that cannot be offered {reason: count} (join_request, write_banned, small,
    # restricted), and groups that fit but did not fit into the plan's number of results.
    rejected: Mapped[dict[str, int] | None] = mapped_column(JSON)
    over_limit: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_text: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DiscoveryCandidate(Base):
    """A group found by a search, with how alive it is (read from its public history, without joining)."""

    __tablename__ = "discovery_candidates"
    __table_args__ = (UniqueConstraint("search_id", "tg_chat_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    search_id: Mapped[int] = mapped_column(ForeignKey("discovery_searches.id", ondelete="CASCADE"), index=True)
    tg_chat_id: Mapped[int] = mapped_column(BigInteger, index=True)  # marked id
    username: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(255))
    members_count: Mapped[int | None] = mapped_column(Integer)
    slowmode: Mapped[bool] = mapped_column(Boolean, default=False)
    channel_title: Mapped[str | None] = mapped_column(String(255))  # comments group of this channel (else a chat)
    channel_username: Mapped[str | None] = mapped_column(String(64))
    # A channel (ADR-062): the row is the channel itself, its numbers are of its posts. For a comments group found by a
    # chat search: the channel's marked id, so joining goes to the channel too.
    is_channel: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    channel_tg_id: Mapped[int | None] = mapped_column(BigInteger)
    avg_views: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # of the recent posts
    avg_comments: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")  # per recent post
    relevance: Mapped[int] = mapped_column(Integer, default=0)  # 0-100, how well it fits the topic (AI)
    score: Mapped[int] = mapped_column(Integer, default=0)  # relevance and liveness together, for the order
    measured: Mapped[bool] = mapped_column(Boolean, default=False)  # the history could be read
    sample_size: Mapped[int] = mapped_column(Integer, default=0)  # messages read
    messages_24h: Mapped[int] = mapped_column(Integer, default=0)  # of the sample; equal to the sample = "at least"
    messages_7d: Mapped[int] = mapped_column(Integer, default=0)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    authors: Mapped[int] = mapped_column(Integer, default=0)  # different people in the sample
    bot_share: Mapped[float] = mapped_column(Float, default=0.0)
    link_share: Mapped[float] = mapped_column(Float, default=0.0)
    # Set: not in the list by default, shown on request ("off_topic": fits the topic worse than the mode asks).
    hidden_reason: Mapped[str | None] = mapped_column(String(16))


class GroupCollection(TimestampMixin, Base):
    """The groups a user chose in a search, joined by a lead account and put into folders (ADR-042)."""

    __tablename__ = "group_collections"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    search_id: Mapped[int | None] = mapped_column(ForeignKey("discovery_searches.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(128), default="")  # the user's name; empty = the AI names the folder
    topic: Mapped[str] = mapped_column(String(200))
    language: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[CollectionStatus] = mapped_column(str_enum(CollectionStatus), default=CollectionStatus.JOINING)
    lead_account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"))
    account_ids: Mapped[list[int]] = mapped_column(JSON, default=list)  # lead first
    chats: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # [{tg_chat_id, username, title}]
    chat_ids: Mapped[list[int]] = mapped_column(JSON, default=list)  # Chat.id of the chats the lead is in
    folders: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # [{title, tg_filter_id, link, chats}]
    target_folder_id: Mapped[int | None] = (
        mapped_column(  # add to this existing folder of the lead instead of a new one
            ForeignKey("account_folders.id", ondelete="SET NULL")
        )
    )
    join_task_id: Mapped[int | None] = mapped_column(ForeignKey("join_tasks.id", ondelete="SET NULL"))
    share_task_id: Mapped[int | None] = mapped_column(ForeignKey("join_tasks.id", ondelete="SET NULL"))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_text: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
