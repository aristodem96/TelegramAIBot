"""The catalog of groups and folders (ADR-031). User schemas never carry the link."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.enums import CatalogKind
from app.schemas.common import ApiModel


class CatalogChatOut(BaseModel):
    title: str


class CatalogEntryOut(BaseModel):
    """What a user sees: no link."""

    id: int
    kind: CatalogKind
    title: str
    description: str | None
    topic: str | None
    tags: list[str]
    members_count: int | None
    request_needed: bool
    chats: list[CatalogChatOut]  # folders
    accounts_in: int  # the user's accounts already in (a folder: in all of its chats)


class CatalogOut(BaseModel):
    items: list[CatalogEntryOut]
    topics: list[str]
    accounts_total: int  # the user's connected accounts


class CatalogJoinIn(BaseModel):
    entry_ids: list[int] = Field(min_length=1, max_length=100)
    account_ids: list[int] = Field(min_length=1, max_length=500)
    interval_seconds: int | None = Field(default=None, ge=0, le=86400)


# ---- the administration ----


class AdminCatalogEntryOut(ApiModel):
    id: int
    kind: CatalogKind
    link: str
    title: str
    description: str | None
    topic: str | None
    tags: list[str]
    members_count: int | None
    request_needed: bool
    chats: list[dict]
    published: bool
    needs_check: bool
    check_error: str | None
    checked_at: datetime | None
    created_at: datetime


class CatalogAddIn(BaseModel):
    links: list[str] = Field(min_length=1, max_length=200)
    topic: str | None = Field(default=None, max_length=64)
    tags: list[str] = Field(default_factory=list, max_length=20)


class CatalogFromSearchIn(BaseModel):
    """Groups of the admin's own topic search (ADR-042, 9.31e) put into the catalog as hidden entries."""

    search_id: int
    candidate_ids: list[int] = Field(min_length=1, max_length=300)
    topic: str | None = Field(default=None, max_length=64, description="the catalog topic; empty = the search topic")


class CatalogFromCollectionIn(BaseModel):
    """The share links of the folders of the admin's collection, as hidden folder entries."""

    collection_id: int
    topic: str | None = Field(default=None, max_length=64)


class CatalogSkipped(BaseModel):
    raw: str
    reason: Literal["INVALID_LINK", "EXISTS"]


class CatalogAddOut(BaseModel):
    added: list[AdminCatalogEntryOut]
    skipped: list[CatalogSkipped]


class CatalogEntryUpdate(BaseModel):
    """Only the sent fields change."""

    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    topic: str | None = Field(default=None, max_length=64)
    tags: list[str] | None = Field(default=None, max_length=20)
    published: bool | None = None


class CatalogCheckIn(BaseModel):
    entry_ids: list[int] = Field(min_length=1, max_length=200)
