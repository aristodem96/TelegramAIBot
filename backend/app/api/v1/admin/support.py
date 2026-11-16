"""Support conversations in the admin area (ADR-052): the same conversations the owner answers in the bot chat."""

from fastapi import APIRouter, Query, Request
from sqlalchemy import case, func, select

from app.api.deps import Admin, Db, Paging, client_ip
from app.api.errors import NotFound
from app.models import SupportChat, SupportMessage, User
from app.schemas.support import (
    AdminSupportChatItem,
    AdminSupportChatList,
    AdminSupportChatOut,
    AdminSupportReplyIn,
    SupportMessageOut,
)
from app.services.events import audit
from app.services.support import chat as support

router = APIRouter(prefix="/support")


def _item(chat: SupportChat, email: str | None, last: SupportMessage | None) -> AdminSupportChatItem:
    return AdminSupportChatItem(
        id=chat.id,
        user_id=chat.user_id,
        email=email,
        guest=chat.user_id is None,
        language=chat.language,
        live=chat.live,
        unread=chat.unread_admin,
        last_message_at=chat.last_message_at,
        last_text=last.text if last else None,
        last_sender=last.sender if last else None,
    )


async def _chat(db: Db, chat_id: int) -> SupportChat:
    chat = await db.get(SupportChat, chat_id)
    if chat is None:
        raise NotFound("SupportChat")
    return chat


async def _detail(db: Db, chat: SupportChat) -> AdminSupportChatOut:
    email = await db.scalar(select(User.email).where(User.id == chat.user_id)) if chat.user_id else None
    messages = await support.messages_of(db, chat.id, limit=500)
    return AdminSupportChatOut(
        **_item(chat, email, messages[-1] if messages else None).model_dump(),
        page=chat.page,
        visitor=await support.describe_visitor(db, chat),
        ai_input_tokens=chat.ai_input_tokens,
        ai_output_tokens=chat.ai_output_tokens,
        messages=[SupportMessageOut.model_validate(m) for m in messages],
    )


@router.get("/chats")
async def admin_support_chats(
    admin: Admin, db: Db, paging: Paging, live: bool | None = Query(default=None)
) -> AdminSupportChatList:
    """Live and unread conversations first, then the latest."""
    query = select(SupportChat, User.email).outerjoin(User, User.id == SupportChat.user_id)
    count = select(func.count()).select_from(SupportChat)
    if live is not None:
        query, count = query.where(SupportChat.live == live), count.where(SupportChat.live == live)
    rows = (
        await db.execute(
            query.order_by(
                SupportChat.live.desc(),
                case((SupportChat.unread_admin > 0, 0), else_=1),
                SupportChat.last_message_at.desc(),
            )
            .limit(paging.limit)
            .offset(paging.offset)
        )
    ).all()
    ids = [chat.id for chat, _ in rows]
    latest = select(func.max(SupportMessage.id)).where(SupportMessage.chat_id.in_(ids)).group_by(SupportMessage.chat_id)
    last = {m.chat_id: m for m in await db.scalars(select(SupportMessage).where(SupportMessage.id.in_(latest)))}
    unread = await db.scalar(select(func.count()).select_from(SupportChat).where(SupportChat.unread_admin > 0))
    return AdminSupportChatList(
        items=[_item(chat, email, last.get(chat.id)) for chat, email in rows],
        total=await db.scalar(count) or 0,
        unread_chats=unread or 0,
    )


@router.get("/chats/{chat_id}")
async def admin_support_chat(chat_id: int, admin: Admin, db: Db) -> AdminSupportChatOut:
    """Opening a conversation marks its live messages as seen."""
    chat = await _chat(db, chat_id)
    if chat.unread_admin:
        chat.unread_admin = 0
        await db.commit()
    return await _detail(db, chat)


@router.post("/chats/{chat_id}/messages")
async def admin_support_reply(
    chat_id: int, body: AdminSupportReplyIn, admin: Admin, db: Db, request: Request
) -> AdminSupportChatOut:
    chat = await _chat(db, chat_id)
    await support.admin_reply(db, chat, body.text.strip(), admin.id)
    audit(db, admin.id, "admin.support.reply", "support_chat", chat.id, ip=client_ip(request))
    await db.commit()
    return await _detail(db, chat)


@router.post("/chats/{chat_id}/close")
async def admin_support_close(chat_id: int, admin: Admin, db: Db, request: Request) -> AdminSupportChatOut:
    """Ends live support: the AI answers this visitor again."""
    chat = await _chat(db, chat_id)
    if await support.close_live(db, chat, admin.id):
        audit(db, admin.id, "admin.support.close", "support_chat", chat.id, ip=client_ip(request))
    await db.commit()
    return await _detail(db, chat)
