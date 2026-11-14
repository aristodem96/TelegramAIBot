"""Leaving groups the account cannot write to (ADR-021): one click / bulk in the panel, or automatically when the
user turned it on and the account got "write forbidden" errors in the chat N times in a row."""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient, utils
from telethon import errors as tg_errors
from telethon.tl.functions.channels import LeaveChannelRequest
from telethon.tl.functions.messages import DeleteChatUserRequest
from telethon.tl.types import InputChannel, InputUserSelf, PeerChannel, PeerChat

from app.core.config import get_settings
from app.models import AccountChat, Chat, TgAccount, User
from app.models.enums import AccountEventType, ChatType
from app.services.events import account_event, audit

# Errors that mean the account will not be able to write to the chat (not temporary, not only media).
WRITE_FORBIDDEN_ERRORS = {
    "ChatWriteForbiddenError",
    "ChatRestrictedError",
    "ChatSendPlainForbiddenError",
    "UserBannedInChannelError",
}
# Already out of the chat: nothing to leave.
_ALREADY_OUT = (
    tg_errors.UserNotParticipantError,
    tg_errors.ChannelPrivateError,
    tg_errors.ChatIdInvalidError,
    tg_errors.ChannelInvalidError,
    tg_errors.PeerIdInvalidError,
)


def is_write_forbidden(exc: BaseException) -> bool:
    return type(exc).__name__ in WRITE_FORBIDDEN_ERRORS


def auto_leave_due(link: AccountChat, chat: Chat) -> bool:
    """Enough "write forbidden" errors in a row; channels without comments are never left (activity uses them)."""
    if chat.type == ChatType.CHANNEL and not chat.linked_chat_id:
        return False
    return (link.write_forbidden_errors or 0) >= get_settings().auto_leave_threshold


@dataclass(slots=True)
class LeaveResult:
    status: str  # left / already_out / skipped
    reason: str | None = None


async def leave(client: TelegramClient, chat: Chat, link: AccountChat) -> bool:
    """Leave the chat in Telegram. False when the account was not in it anymore. FloodWait propagates."""
    real_id, peer_type = utils.resolve_id(chat.tg_chat_id)
    try:
        if peer_type is PeerChat:
            await client(DeleteChatUserRequest(chat_id=real_id, user_id=InputUserSelf()))
        elif peer_type is PeerChannel and link.access_hash is not None:
            await client(LeaveChannelRequest(InputChannel(real_id, link.access_hash)))
        else:
            raise LookupError(f"Cannot build a peer for chat {chat.tg_chat_id}: re-sync the account chats")
    except _ALREADY_OUT:
        return False
    return True


async def leave_chat(
    db: AsyncSession,
    client: TelegramClient,
    account: TgAccount,
    chat_id: int,
    *,
    reason: str,
    actor_user_id: int | None = None,
    auto: bool = False,
) -> LeaveResult:
    """Leave one chat and record it (link: not a member, excluded from sending; event + audit). With `auto`,
    only when the owner enabled auto-leave and the chat qualifies. Commits."""
    link = await db.scalar(
        select(AccountChat).where(AccountChat.account_id == account.id, AccountChat.chat_id == chat_id)
    )
    chat = await db.get(Chat, chat_id)
    if link is None or chat is None:
        return LeaveResult("skipped", "NOT_LINKED")
    if not link.is_member:
        return LeaveResult("already_out")
    if auto:
        user = await db.get(User, account.user_id)
        if user is None or not user.auto_leave_forbidden_chats:
            return LeaveResult("skipped", "AUTO_LEAVE_OFF")
        if not auto_leave_due(link, chat):
            return LeaveResult("skipped", "NOT_DUE")
    left = await leave(client, chat, link)
    mark_left(db, account, chat, link, reason=reason, actor_user_id=actor_user_id, auto=auto)
    await db.commit()
    return LeaveResult("left" if left else "already_out", reason)


def mark_left(
    db: AsyncSession,
    account: TgAccount,
    chat: Chat,
    link: AccountChat,
    *,
    reason: str,
    actor_user_id: int | None,
    auto: bool = False,
) -> None:
    """Record that the account left the chat (not a member, excluded from sending; event + audit). Caller commits."""
    link.is_member = False
    link.is_excluded = True
    link.excluded_reason = f"left: {reason}"
    link.excluded_at = datetime.now(UTC)
    account_event(db, account.id, AccountEventType.CHAT_LEFT, chat_id=chat.id, title=chat.title, reason=reason,
                  auto=auto)  # fmt: skip
    audit(db, actor_user_id, "chat.leave", "account_chat", link.id, account_id=account.id, chat_id=chat.id,
          reason=reason, auto=auto)  # fmt: skip
