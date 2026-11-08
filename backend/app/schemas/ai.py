from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.common import ApiModel
from app.schemas.posts import HTML_MAX, IssueOut

EditAction = Literal["rewrite", "shorten", "expand", "translate"]


class GenerateIn(BaseModel):
    """A task to write from, or a saved template (the template brings its own task, brand and settings)."""

    task: str | None = Field(default=None, max_length=4000, description="What to write: topic, style, language ...")
    template_id: int | None = None
    variants: int | None = Field(default=None, ge=1, le=5, description="Default: 3, or the template's number")
    with_media: bool = Field(default=False, description="The post will get media: the caption limit applies")
    premium_emoji: bool = Field(default=False, description="Let the AI use the user's own Premium emoji")


class EditIn(BaseModel):
    """Edit a saved post (`post_id`) or text from the editor that is not saved yet (`html`)."""

    post_id: int | None = None
    html: str | None = Field(default=None, max_length=HTML_MAX)
    with_media: bool = Field(default=False, description="With `html`: the post has media (caption limit)")
    action: EditAction
    language: str | None = Field(default=None, max_length=64, description="translate: the target language")
    instruction: str | None = Field(default=None, max_length=1000)
    variants: int = Field(default=1, ge=1, le=3)


class VariantOut(BaseModel):
    html: str
    text: str
    entities: list[dict[str, Any]]
    length: int  # in UTF-16 units
    ok: bool  # parsed, valid and within the limits of any sender
    format_errors: list[str]
    issues: list[IssueOut]


class UsageOut(BaseModel):
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    total: int


class GenerationOut(BaseModel):
    model: str
    usage: UsageOut
    variants: list[VariantOut]


# ---- templates ----


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    task: str = Field(max_length=4000)
    brand: str | None = Field(default=None, max_length=8000, description="About the brand, product, audience (cached)")
    variants: int = Field(default=3, ge=1, le=5)
    with_media: bool = False
    premium_emoji: bool = False


class TemplateUpdate(BaseModel):
    """Only the fields that are sent change; `brand: null` clears the brand description."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    task: str | None = Field(default=None, max_length=4000)
    brand: str | None = Field(default=None, max_length=8000)
    variants: int | None = Field(default=None, ge=1, le=5)
    with_media: bool | None = None
    premium_emoji: bool | None = None


class TemplateOut(ApiModel):
    id: int
    name: str
    task: str
    brand: str | None
    variants: int
    with_media: bool
    premium_emoji: bool
    created_at: datetime
    updated_at: datetime


# ---- token usage ----


class UsageByKind(BaseModel):
    kind: str  # generate / edit / campaign ...
    requests: int
    tokens: int


class UsageByDay(BaseModel):
    day: date
    requests: int
    tokens: int


class UsageReport(BaseModel):
    days: int
    since: datetime
    requests: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int  # cheap: repeated context served from the cache
    cache_write_tokens: int
    total: int
    by_kind: list[UsageByKind]
    by_day: list[UsageByDay]


# ---- AI chat that puts a campaign together (ADR-035) ----


class AiChatMessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    language: Literal["uk", "en", "ru"] = "uk"  # the interface language: the AI answers in it


class AiChatItemOut(BaseModel):
    """One line of the chat as the panel shows it: a message, or a card of a campaign the AI saved / asks to start /
    started."""

    kind: Literal["user", "assistant", "campaign", "confirm_start", "started"]
    text: str | None = None
    campaign_id: int | None = None
    at: datetime


class AiChatOut(BaseModel):
    id: int
    title: str
    items: list[AiChatItemOut]
    turns: int
    max_turns: int
    campaign_ids: list[int]
    pending_start_campaign_id: int | None
    created_at: datetime
    updated_at: datetime


class AiChatSummaryOut(BaseModel):
    id: int
    title: str
    turns: int
    campaign_ids: list[int]
    updated_at: datetime
