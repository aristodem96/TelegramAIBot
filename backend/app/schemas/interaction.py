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
BrowseScope = Literal["channels", "groups", "both"]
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
    browse_enabled: bool = Field(default=True, description="Scroll chats, view and like posts between messages")
    browse_scope: BrowseScope = "both"
    browse_reaction_chance: int | None = Field(default=None, ge=0, le=100, description="%; empty = by intensity")


class GroupUpdate(BaseModel):
    """Only the sent fields change. `language: null` = every account its own; `ends_at: null` = until stopped."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    intensity: InteractionIntensity | None = None
    active_from_hour: int | None = Field(default=None, ge=0, le=23)
    active_to_hour: int | None = Field(default=None, ge=0, le=23)
    timezone: str | None = Field(default=None, max_length=64)
    language: str | None = Field(default=None, max_length=16)
    ends_at: datetime | None = None
    browse_enabled: bool | None = None
    browse_scope: BrowseScope | None = None
    browse_reaction_chance: int | None = Field(default=None, ge=0, le=100, description="null = by intensity")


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
    # How its last step ended: sent / ended / reacted / nothing / browsed / idle / no_peer / ai_error / not_ready /
    # flood_wait / restricted / spam_suspected / dead / error / no_connection; the note is the reason code (idle,
    # browsed, reacted), the partner (sent, ended, no_peer) or the error.
    last_step_at: datetime | None
    last_step: str | None
    last_step_note: str | None
    sent_24h: int  # lines the account wrote in 24 hours, in any group (the per-account limit)
    dialogs_started_24h: int  # dialogs the account started in 24 hours, in any group (the per-account limit)
    active_dialogs: int
    has_persona: bool
    # Browsing by persona (ADR-037): the account's own chats picked by the AI; null = not picked yet (or no chats /
    # no interests), 0 = none of its chats fits the interests (it browses all of them).
    browse_chats: int | None
    browse_topics: list[str]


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
    browse_enabled: bool
    browse_scope: BrowseScope
    browse_reaction_chance: int | None  # null = by intensity
    browse_reaction_default: int  # the intensity's value, shown as the hint
    members_total: int
    members_active: int  # members that take part now (not left, not paused, the account works)
    pair_actions: bool  # dialogs and reactions to a partner need at least two such members
    working_now: bool  # inside the working hours of the group
    messages_24h: int
    dialogs_active: int


class GroupDetail(GroupOut):
    members: list[MemberOut]
    max_messages_per_day: int  # per account, all groups together
    max_new_dialogs_per_day: int  # per account, all groups together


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
