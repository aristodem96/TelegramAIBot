from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.models.enums import (
    AccountStatus,
    InteractionGroupStatus,
    InteractionIntensity,
    InteractionMemberStatus,
    InteractionPairStatus,
)

MessageLength = Literal["very short", "short", "medium"]
EmojiHabit = Literal["never", "rarely", "often"]


class GroupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    account_ids: list[int] = Field(min_length=1, max_length=500)
    intensity: InteractionIntensity = InteractionIntensity.MEDIUM
    language: str | None = Field(default=None, max_length=16, description="ISO 639-1; empty = every account its own")
    active_from_hour: int = Field(default=9, ge=0, le=23)
    active_to_hour: int = Field(default=23, ge=0, le=23, description="Equal to the start = around the clock")
    timezone: str | None = Field(default=None, max_length=64, description="IANA name; empty = the user's time zone")
    ends_at: datetime | None = Field(default=None, description="With a time zone; empty = until stopped")


class GroupUpdate(BaseModel):
    """Only the sent fields change. `language: null` = every account its own; `ends_at: null` = until stopped."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    intensity: InteractionIntensity | None = None
    active_from_hour: int | None = Field(default=None, ge=0, le=23)
    active_to_hour: int | None = Field(default=None, ge=0, le=23)
    timezone: str | None = Field(default=None, max_length=64)
    language: str | None = Field(default=None, max_length=16)
    ends_at: datetime | None = None


class MembersAdd(BaseModel):
    account_ids: list[int] = Field(min_length=1, max_length=500)


class MemberOut(BaseModel):
    account_id: int
    account_name: str
    account_username: str | None
    account_status: AccountStatus
    account_paused_until: datetime | None
    status: InteractionMemberStatus
    left_reason: str | None
    paused_until: datetime | None
    next_action_at: datetime | None
    sent_24h: int
    active_dialogs: int
    has_persona: bool


class GroupOut(BaseModel):
    id: int
    name: str
    status: InteractionGroupStatus
    intensity: InteractionIntensity
    active_from_hour: int
    active_to_hour: int
    timezone: str
    language: str | None
    ends_at: datetime | None
    started_at: datetime | None
    created_at: datetime
    members_total: int
    members_active: int  # members that take part now (not left, not paused, the account works)
    pair_actions: bool  # dialogs and reactions to a partner need at least two such members
    working_now: bool  # inside the working hours of the group
    messages_24h: int
    dialogs_active: int


class GroupDetail(GroupOut):
    members: list[MemberOut]


class StopOut(BaseModel):
    closed_dialogs: int
    group: GroupDetail


class PersonaOut(BaseModel):
    account_id: int
    account_name: str
    persona: dict[str, Any] | None  # language, style, interests, message_length, emoji, quirks
    default_language: str | None  # language of the account's client, used when the persona is generated


class PersonaUpdate(BaseModel):
    """Only the sent fields change."""

    language: str | None = Field(default=None, max_length=16)
    style: str | None = Field(default=None, max_length=500)
    interests: list[str] | None = Field(default=None, max_length=10)
    message_length: MessageLength | None = None
    emoji: EmojiHabit | None = None
    quirks: str | None = Field(default=None, max_length=500)


class PersonaGenerate(BaseModel):
    hint: str | None = Field(default=None, max_length=500, description="The user's wishes for the persona")


class DialogOut(BaseModel):
    id: int
    account_a_id: int
    account_a_name: str
    account_b_id: int
    account_b_name: str
    status: InteractionPairStatus
    topic: str | None
    language: str | None
    messages_count: int
    last_message_at: datetime | None
    created_at: datetime
    closed_at: datetime | None


class MessageOut(BaseModel):
    id: int
    sender_account_id: int
    sender_name: str
    text: str
    ai_tokens: int
    created_at: datetime


class DialogMessages(BaseModel):
    dialog: DialogOut
    messages: list[MessageOut]
