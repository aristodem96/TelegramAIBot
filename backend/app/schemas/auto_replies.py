from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import AutoReplyMode, AutoReplyStatus
from app.schemas.common import ApiModel


class AutoReplyTemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    mode: AutoReplyMode = AutoReplyMode.TEXT
    post_ids: list[int] = Field(default_factory=list, max_length=5, description="Text mode: one of them at random")
    instruction: str | None = Field(default=None, max_length=2000, description="AI mode: what to answer")
    about: str | None = Field(default=None, max_length=4000, description="AI mode: the product the answers rely on")
    delay_min_seconds: int = Field(default=60, ge=0, le=3600)
    delay_max_seconds: int = Field(default=240, ge=0, le=3600)
    skip_contacts: bool = True


class AutoReplyTemplateUpdate(BaseModel):
    """Only the sent fields change."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    mode: AutoReplyMode | None = None
    post_ids: list[int] | None = Field(default=None, max_length=5)
    instruction: str | None = Field(default=None, max_length=2000)
    about: str | None = Field(default=None, max_length=4000)
    delay_min_seconds: int | None = Field(default=None, ge=0, le=3600)
    delay_max_seconds: int | None = Field(default=None, ge=0, le=3600)
    skip_contacts: bool | None = None


class AutoReplyTemplateOut(ApiModel):
    id: int
    name: str
    mode: AutoReplyMode
    post_ids: list[int]
    instruction: str | None
    about: str | None
    delay_min_seconds: int
    delay_max_seconds: int
    skip_contacts: bool
    campaigns: int  # campaigns that use it
    replies_24h: int  # people answered with it in the last 24 hours
    created_at: datetime


class AutoReplyOut(ApiModel):
    """One answered person (the journal, "Incoming")."""

    id: int
    account_id: int
    account_name: str | None
    template_id: int | None
    template_name: str | None
    campaign_id: int | None
    campaign_name: str | None
    peer_tg_id: str  # Telegram ids exceed JS safe integers
    peer_name: str | None
    peer_username: str | None
    incoming_text: str | None
    reply_text: str | None
    status: AutoReplyStatus
    error_code: str | None
    created_at: datetime
