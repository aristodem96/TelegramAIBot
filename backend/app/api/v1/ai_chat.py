"""AI chat that puts a campaign together (ADR-035). One user message is one AI request against the plan's quota;
the AI saves campaigns as drafts and starts one only after the user confirms (or the user presses Start)."""

from typing import Annotated

import anthropic
from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.api.deps import CurrentUser, Db, get_owned_or_404, get_throttle
from app.api.errors import ApiError, NotFound
from app.api.limits import check_ai_rate
from app.core.config import get_settings
from app.models import AiChat, User
from app.schemas.ai import AiChatItemOut, AiChatMessageIn, AiChatOut, AiChatSummaryOut
from app.services.ai.campaign_chat import model_name, run_turn, title_from
from app.services.ai.generator import AiError, make_client, record_usage
from app.services.auth import Throttle

router = APIRouter(prefix="/ai/chats", tags=["ai"])
LIST_LIMIT = 30


def get_ai_client() -> anthropic.AsyncAnthropic:
    """The Anthropic client (replaced in tests). 400 `AI_NOT_CONFIGURED` without a key."""
    return make_client()


Client = Annotated[anthropic.AsyncAnthropic, Depends(get_ai_client)]
T = Annotated[Throttle, Depends(get_throttle)]


def _out(chat: AiChat) -> AiChatOut:
    return AiChatOut(
        id=chat.id,
        title=chat.title,
        items=[AiChatItemOut.model_validate(i) for i in chat.items],
        turns=chat.turns,
        max_turns=get_settings().ai_chat_max_turns,
        campaign_ids=list(chat.campaign_ids),
        pending_start_campaign_id=chat.pending_start_campaign_id,
        created_at=chat.created_at,
        updated_at=chat.updated_at,
    )


async def _turn(db: Db, client: anthropic.AsyncAnthropic, user: User, chat: AiChat, body: AiChatMessageIn) -> None:
    """The whole turn is one transaction: if the AI fails, nothing of it stays (not even a campaign it saved)."""
    try:
        usage = await run_turn(db, client, chat, body.text.strip(), timezone=user.timezone, language=body.language)
    except AiError:
        await db.rollback()
        raise
    await record_usage(db, user.id, "campaign_chat", model_name(), usage)
    await db.commit()
    await db.refresh(chat)


@router.get("")
async def list_ai_chats(user: CurrentUser, db: Db) -> list[AiChatSummaryOut]:
    """The user's recent chats, the latest first (kept for 30 days)."""
    chats = await db.scalars(
        select(AiChat).where(AiChat.user_id == user.id).order_by(AiChat.updated_at.desc()).limit(LIST_LIMIT)
    )
    return [
        AiChatSummaryOut(
            id=c.id, title=c.title, turns=c.turns, campaign_ids=list(c.campaign_ids), updated_at=c.updated_at
        )
        for c in chats
    ]


@router.post("", status_code=201)
async def start_ai_chat(body: AiChatMessageIn, user: CurrentUser, db: Db, client: Client, throttle: T) -> AiChatOut:
    """A new chat with the first message; the answer comes in the same response (it may take a while)."""
    await check_ai_rate(user.id, throttle, db)
    chat = AiChat(user_id=user.id, title=title_from(body.text), history=[], items=[], campaign_ids=[], turns=0)
    db.add(chat)
    await db.flush()
    await _turn(db, client, user, chat, body)
    return _out(chat)


@router.get("/{chat_id}")
async def get_ai_chat(chat_id: int, user: CurrentUser, db: Db) -> AiChatOut:
    return _out(await get_owned_or_404(db, AiChat, chat_id, user.id))


@router.post("/{chat_id}/messages")
async def send_ai_message(
    chat_id: int, body: AiChatMessageIn, user: CurrentUser, db: Db, client: Client, throttle: T
) -> AiChatOut:
    """The next message. 409 `AI_CHAT_TOO_LONG` after the per-chat limit: start a new chat."""
    chat = await db.scalar(select(AiChat).where(AiChat.id == chat_id).with_for_update())  # one turn at a time
    if chat is None or chat.user_id != user.id:
        raise NotFound("AiChat")
    if chat.turns >= get_settings().ai_chat_max_turns:
        raise ApiError(409, "AI_CHAT_TOO_LONG", "The chat is too long, start a new one")
    await check_ai_rate(user.id, throttle, db)
    await _turn(db, client, user, chat, body)
    return _out(chat)


@router.delete("/{chat_id}", status_code=204)
async def delete_ai_chat(chat_id: int, user: CurrentUser, db: Db) -> None:
    """Deletes the conversation; campaigns it saved stay."""
    chat = await get_owned_or_404(db, AiChat, chat_id, user.id)
    await db.delete(chat)
    await db.commit()

