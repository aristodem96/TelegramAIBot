from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.common import ApiModel


class LinkCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120, description="what the owner sees, e.g. 'Channel X, post of 12 Nov'")
    target: str = Field(default="/", max_length=200, description="a path of this site: /, /register, /#pricing ...")


class LinkUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    target: str | None = Field(default=None, max_length=200)
    is_active: bool | None = None


class LinkTotals(BaseModel):
    clicks: int  # visits of people (previews and crawlers are counted apart)
    unique: int  # distinct visitors
    bots: int  # link previews, crawlers: not clicks
    last_visit: datetime | None
    registrations: int  # users who signed up after coming through this link
    paid: int  # of them, users who paid for a plan


class LinkOut(ApiModel):
    id: int
    code: str
    name: str
    target: str
    is_active: bool
    created_at: datetime
    totals: LinkTotals


class DayPoint(BaseModel):
    date: str
    clicks: int
    unique: int


class TopItem(BaseModel):
    value: str | None  # null = unknown
    count: int


class VisitOut(ApiModel):
    visited_at: datetime
    is_bot: bool
    device: str
    browser: str
    os: str
    language: str | None
    country: str | None
    referrer: str | None
    new_visitor: bool


class LinkDetailOut(BaseModel):
    link: LinkOut
    returning: int  # visits of people who had been on this link before
    series: list[DayPoint]
    referrers: list[TopItem]
    devices: list[TopItem]
    browsers: list[TopItem]
    systems: list[TopItem]
    languages: list[TopItem]
    countries: list[TopItem]
    recent: list[VisitOut]
