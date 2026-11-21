from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.enums import CollectionStatus, DiscoveryMode, DiscoveryStatus
from app.schemas.common import ApiModel


class SearchCreate(BaseModel):
    topic: str = Field(min_length=2, max_length=200)
    account_id: int
    min_members: int = Field(default=0, ge=0, le=10_000_000)
    mode: DiscoveryMode = Field(
        default=DiscoveryMode.PRECISE, description="precise: quick, close to the topic; broad: many queries, wider"
    )
    fresh: bool = Field(default=False, description="do not use the cache of earlier answers (slower, more requests)")
    kind: Literal["chats", "channels"] = Field(
        default="chats", description="chats: groups; channels: channels with comments under their posts (ADR-062)"
    )


class DiscoveryLimitsOut(ApiModel):
    searches_per_day: int | None  # null = unlimited
    used: int  # searches started in the last 24 hours
    results_limit: int | None  # groups shown in one search; null = unlimited
    cooldowns: dict[int, int]  # account id -> seconds Telegram asked it to wait (only accounts that wait)
    folder_chats: int  # chats a folder holds at most (an account without Premium)
    folder_chats_premium: int  # ... with Premium


class CandidateOut(ApiModel):
    id: int
    username: str
    title: str
    members_count: int | None
    slowmode: bool
    channel_title: str | None = None  # set: this is the comments group of that channel, not a chat
    channel_username: str | None = None
    relevance: int  # 0-100, how well the group fits the topic
    score: int  # relevance and liveness together: the order of the list
    measured: bool  # the history could be read; otherwise the numbers below are empty
    sample_size: int
    messages_24h: int  # per day (extrapolated when the sample is shorter)
    messages_7d: int
    last_message_at: datetime | None
    authors: int
    bot_share: float
    link_share: float
    hidden_reason: str | None = None  # set: dropped (off_topic), shown only on request
    is_channel: bool = False  # a channel with comments (ADR-062): the numbers are of its posts
    channel_tg_id: int | None = None
    avg_views: int = 0  # of its recent posts (a channel)
    avg_comments: float = 0.0  # per recent post (a channel)
    accounts_in: int = 0  # accounts of the user that are in the group already
    accounts_total: int = 0


class SearchOut(ApiModel):
    id: int
    account_id: int
    topic: str
    min_members: int
    mode: DiscoveryMode
    kind: str = "chats"  # chats / channels (ADR-062)
    status: DiscoveryStatus
    stage: str  # queued / keywords / search / rating / measure / done / failed
    progress_done: int
    progress_total: int
    language: str | None
    found_total: int
    rejected: dict[str, int] | None = None  # public groups not offered, by reason (join_request, write_banned ...)
    over_limit: int = 0  # groups that fit but are over the plan's number of results
    results_limit: int | None
    error_code: str | None
    error_text: str | None
    created_at: datetime
    finished_at: datetime | None
    candidates: list[CandidateOut] | None = None  # when the search is done


class CollectionCreate(BaseModel):
    search_id: int
    candidate_ids: list[int] = Field(min_length=1, max_length=300)
    account_ids: list[int] = Field(
        min_length=1, max_length=100, description="the first one joins and builds the folders"
    )
    title: str | None = Field(default=None, max_length=12, description="the folder name; empty = the AI names it")
    folder_id: int | None = Field(
        default=None,
        description="add the groups to this existing folder of the first account instead of making a new one",
    )


class CollectionChatOut(BaseModel):
    username: str
    title: str


class CollectionFolderOut(BaseModel):
    account_id: int
    title: str
    link: str | None  # the share link of the folder, when Telegram gave one
    chats_count: int


class CollectionJoinOut(BaseModel):
    """Progress of the joining task (the lead account joins the groups, then the others join by the folder links)."""

    total: int
    done: int
    failed: int


class CollectionOut(ApiModel):
    id: int
    topic: str
    title: str
    language: str | None
    status: CollectionStatus
    lead_account_id: int
    account_ids: list[int]
    target_folder_id: int | None = None  # set: the groups were added to this existing folder
    chats: list[CollectionChatOut]
    folders: list[CollectionFolderOut]
    join_task_id: int | None
    share_task_id: int | None
    join: CollectionJoinOut | None = None
    error_code: str | None
    error_text: str | None
    created_at: datetime
    finished_at: datetime | None
