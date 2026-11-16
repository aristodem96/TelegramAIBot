"""The support chat at the bottom right of every page (ADR-052): guests and logged-in users. The AI answers until the
visitor asks for live support; then the owner answers through the bot or the admin area."""

import logging
from typing import Annotated

import anthropic
from fastapi import APIRouter, Depends, Header, Request

from app.api.deps import Db, OptionalUser, client_ip, get_throttle
from app.api.errors import ApiError
from app.core.config import get_settings
from app.models import SupportChat, User
from app.schemas.support import SupportChatOut, SupportLiveIn, SupportMessageIn, SupportMessageOut
from app.services.ai.generator import AiError, make_client
from app.services.auth import Throttle
from app.services.support import chat as support
from app.services.support.bot import SupportBot, make_bot

router = APIRouter(prefix="/support", tags=["support"])
log = logging.getLogger("support")

DAY, HOUR = 86400, 3600
KEY_PATTERN = r"^[A-Za-z0-9_-]{32,128}$"


def get_support_ai() -> anthropic.AsyncAnthropic | None:
    """The Anthropic client, or `None` without a key (the visitor is offered live support instead)."""
    try:
        return make_client()
    except AiError:
        return None


def get_support_bot() -> SupportBot | None:
    return make_bot()


T = Annotated[Throttle, Depends(get_throttle)]
Ai = Annotated[anthropic.AsyncAnthropic | None, Depends(get_support_ai)]
Bot = Annotated[SupportBot | None, Depends(get_support_bot)]
GuestKey = Annotated[
    str | None,
    Header(alias="X-Support-Key", pattern=KEY_PATTERN, description="A guest's random key kept in the browser"),
]


class Visitor:
    def __init__(self, user: User | None, key: str | None) -> None:
        if user is None and key is None:
            raise ApiError(400, "SUPPORT_NO_VISITOR", "Log in or send X-Support-Key")
        self.user = user
        self.key_hash = support.guest_hash(key) if key else None

    @property
    def user_id(self) -> int | None:
        return self.user.id if self.user else None

    @property
    def tag(self) -> str:
        return f"u{self.user.id}" if self.user else f"g{(self.key_hash or '')[:24]}"


def get_visitor(user: OptionalUser, key: GuestKey = None) -> Visitor:
    return Visitor(user, key)


V = Annotated[Visitor, Depends(get_visitor)]


def _out(chat: SupportChat | None, messages: list) -> SupportChatOut:
    return SupportChatOut(
        id=chat.id if chat else None,
        live=chat.live if chat else False,
        unread=chat.unread_user if chat else 0,
        messages=[SupportMessageOut.model_validate(m) for m in messages],
    )


async def _chat_for_writing(db: Db, visitor: Visitor, throttle: Throttle, request: Request) -> SupportChat:
    chat = await support.find_chat(db, visitor.user_id, visitor.key_hash)
    if chat is not None:
        return chat
    if visitor.user is None:  # new guest conversations are limited per IP
        key = f"throttle:support:new:{client_ip(request) or '-'}"
        await throttle.check(key, get_settings().support_guest_chats_per_ip_day)
        await throttle.hit(key, DAY)
    chat = SupportChat(user_id=visitor.user_id, guest_key_hash=None if visitor.user else visitor.key_hash)
    db.add(chat)
    await db.flush()
    return chat


@router.get("/chat")
async def support_chat(db: Db, visitor: V, after_id: int = 0) -> SupportChatOut:
    """The conversation (messages after `after_id`, for polling); `id` is null before the first message."""
    chat = await support.find_chat(db, visitor.user_id, visitor.key_hash)
    messages = await support.messages_of(db, chat.id, after_id) if chat else []
    await db.commit()  # a guest conversation may have just moved to the logged-in user
    return _out(chat, messages)


@router.post("/messages")
async def support_send(
    body: SupportMessageIn, db: Db, visitor: V, throttle: T, request: Request, ai: Ai, bot: Bot
) -> SupportChatOut:
    """The visitor's message and what follows it (the AI's answer or a system note). 422 `SUPPORT_TEXT_TOO_LONG`,
    429 `TOO_MANY_ATTEMPTS`."""
    settings = get_settings()
    text = body.text.strip()
    if not text:
        raise ApiError(422, "VALIDATION_ERROR", "Empty message", params={"fields": {"text": "empty"}})
    if len(text) > settings.support_message_max:
        raise ApiError(
            422, "SUPPORT_TEXT_TOO_LONG", "Message is too long", params={"max": settings.support_message_max}
        )
    key = f"throttle:support:msg:{visitor.tag}"
    await throttle.check(key, settings.support_messages_per_hour)
    await throttle.hit(key, HOUR)

    chat = await _chat_for_writing(db, visitor, throttle, request)
    chat.language, chat.page = body.language, body.page or chat.page
    message = await support.add_message(db, chat, support.USER, text)
    if chat.live:
        await support.forward_to_owner(db, chat, message, bot)
    elif support.wants_live(text):
        await support.go_live(db, chat, bot)
    else:
        await _answer(db, chat, visitor, throttle, ai)
    await db.commit()
    return _out(chat, await support.messages_of(db, chat.id, message.id - 1))


async def _answer(
    db: Db, chat: SupportChat, visitor: Visitor, throttle: Throttle, ai: anthropic.AsyncAnthropic | None
) -> None:
    settings = get_settings()
    limit = settings.support_ai_per_day_user if visitor.user else settings.support_ai_per_day_guest
    key = f"throttle:support:ai:{visitor.tag}"
    if await throttle.reached(key, limit):
        await support.add_message(db, chat, support.SYSTEM, support.AI_LIMIT)
        return
    if ai is None:
        await support.add_message(db, chat, support.SYSTEM, support.AI_ERROR)
        return
    await throttle.hit(key, DAY)
    try:
        text = await support.ai_answer(ai, db, chat)
    except AiError as exc:
        log.warning("support AI failed for chat %s: %s", chat.id, exc.code)
        await support.add_message(db, chat, support.SYSTEM, support.AI_ERROR)
        return
    await support.add_message(db, chat, support.AI, text)


@router.post("/live")
async def support_live(
    body: SupportLiveIn, db: Db, visitor: V, throttle: T, request: Request, bot: Bot
) -> SupportChatOut:
    """The "Live support" button: the owner is told, the AI goes silent until the owner closes live support."""
    chat = await _chat_for_writing(db, visitor, throttle, request)
    chat.language, chat.page = body.language, body.page or chat.page
    note = await support.go_live(db, chat, bot)
    await db.commit()
    return _out(chat, [note] if note else [])


@router.post("/read", status_code=204)
async def support_read(db: Db, visitor: V) -> None:
    chat = await support.find_chat(db, visitor.user_id, visitor.key_hash)
    if chat is not None:
        chat.unread_user = 0
    await db.commit()
