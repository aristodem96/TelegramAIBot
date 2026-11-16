from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import ApiModel

Language = Literal["uk", "ru", "en"]


class SupportMessageOut(ApiModel):
    id: int
    sender: Literal["user", "ai", "admin", "system"]
    text: str  # a system message's text is a code: live_on / live_off / ai_limit / ai_error
    created_at: datetime


class SupportChatOut(BaseModel):
    """The visitor's conversation; `id` is null before the first message."""

    id: int | None
    live: bool
    unread: int  # support answers the visitor has not seen
    messages: list[SupportMessageOut]


class SupportMessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    language: Language = "uk"
    page: str | None = Field(default=None, max_length=255)


class SupportLiveIn(BaseModel):
    language: Language = "uk"
    page: str | None = Field(default=None, max_length=255)


class AdminSupportChatItem(BaseModel):
    id: int
    user_id: int | None
    email: str | None
    guest: bool
    language: str
    live: bool
    unread: int  # live messages the support has not seen
    last_message_at: datetime
    last_text: str | None
    last_sender: str | None


class AdminSupportChatList(BaseModel):
    items: list[AdminSupportChatItem]
    total: int
    unread_chats: int  # conversations with unseen live messages (the tab's badge)


class AdminSupportChatOut(AdminSupportChatItem):
    page: str | None
    visitor: str
    ai_input_tokens: int
    ai_output_tokens: int
    messages: list[SupportMessageOut]


class AdminSupportReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
