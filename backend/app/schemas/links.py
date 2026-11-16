from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import ApiModel

Currency = Literal["UAH", "USD"]
TouchKind = Literal["link", "utm", "search", "referral", "direct"]


class Touch(BaseModel):
    """Where a visitor came from, as the browser saw it on the first page of a visit (ADR-054)."""

    kind: TouchKind
    ref: str | None = Field(default=None, max_length=16)  # the code of a tracked link
    source: str | None = Field(default=None, max_length=100)
    medium: str | None = Field(default=None, max_length=100)
    campaign: str | None = Field(default=None, max_length=100)
    content: str | None = Field(default=None, max_length=100)
    term: str | None = Field(default=None, max_length=100)
    referrer: str | None = Field(default=None, max_length=120)  # host only
    landing: str | None = Field(default=None, max_length=200)  # path of the first page
    at: datetime | None = None


class SourceIn(BaseModel):
    """The first and the last touch kept by the browser; sent once, with the registration."""

    first: Touch | None = None
    last: Touch | None = None


class LinkCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120, description="what the owner sees, e.g. 'Channel X, post of 12 Nov'")
    target: str = Field(default="/", max_length=200, description="a path of this site: /, /register, /#pricing ...")
    cost: Decimal | None = Field(default=None, ge=0, le=10_000_000, description="what the placement cost")
    cost_currency: Currency = "UAH"


class LinkUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    target: str | None = Field(default=None, max_length=200)
    is_active: bool | None = None
    cost: Decimal | None = Field(default=None, ge=0, le=10_000_000)
    clear_cost: bool = False  # true: the placement was free / the cost is unknown
    cost_currency: Currency | None = None


class Funnel(BaseModel):
    """What the users of one link / source did (ADR-054); `revenue` is the sum of their paid invoices, USDT."""

    registrations: int = 0
    verified: int = 0  # confirmed the e-mail (Telegram sign-ups have nothing to confirm and count)
    connected: int = 0  # connected at least one Telegram account
    launched: int = 0  # started at least one campaign
    paid: int = 0  # paid for a plan at least once
    revenue: Decimal = Decimal(0)


class LinkTotals(Funnel):
    clicks: int  # visits of people (previews and crawlers are counted apart)
    unique: int  # distinct visitors
    bots: int  # link previews, crawlers: not clicks
    last_visit: datetime | None


class LinkOut(ApiModel):
    id: int
    code: str
    name: str
    target: str
    is_active: bool
    created_at: datetime
    cost: Decimal | None
    cost_currency: Currency
    cost_usd: Decimal | None  # the cost at the rate of the report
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


class SourceRow(Funnel):
    kind: Literal["link", "utm", "search", "referral", "direct", "unknown"]  # unknown: registered before ADR-054
    source: str | None
    medium: str | None
    campaign: str | None
    cost_usd: Decimal | None = None  # only for tracked links (their cost)


class SourcesOut(BaseModel):
    days: int | None  # null = all time
    uah_per_usd: Decimal
    total: Funnel
    rows: list[SourceRow]


class RateIn(BaseModel):
    uah_per_usd: Decimal = Field(gt=0, le=1000)
