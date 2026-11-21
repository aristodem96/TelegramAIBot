"""Leaving groups the account cannot write to (ADR-021): one click / bulk in the panel, or automatically when the
user turned it on and the account got "write forbidden" errors in the chat N times in a row."""

import logging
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
from app.models.enums import AccountEventType, AccountStatus, ChatType
from app.services.analytics.problems import close_chat_problems
from app.services.events import account_event, audit
from app.services.telegram.errors import is_paid_messages_required, is_topic_closed

log = logging.getLogger(__name__)

# Errors that mean the account will not be able to write to the chat (not temporary, not only media).
WRITE_FORBIDDEN_ERRORS = {
    "ChatWriteForbiddenError",
    "ChatRestrictedError",
    "ChatSendPlainForbiddenError",
    "UserBannedInChannelError",
}
# The session itself is gone: not a problem of this group (the account is marked dead elsewhere).
_DEAD_SESSION = {"AuthKeyUnregisteredError", "AuthKeyDuplicatedError", "SessionRevokedError", "UserDeactivatedError",
                 "UserDeactivatedBanError", "SessionExpiredError", "AuthKeyInvalidError"}  # fmt: skip
# Already out of the chat: nothing to leave.
_ALREADY_OUT = (
    tg_errors.UserNotParticipantError,
    tg_errors.ChannelPrivateError,
    tg_errors.ChatIdInvalidError,
    tg_errors.ChannelInvalidError,
    tg_errors.PeerIdInvalidError,
)


def is_write_forbidden(exc: BaseException) -> bool:
    """The account cannot write to the chat for free: the errors above, Telegram Stars asked for a message, or the
    topic of a forum group is closed."""
    return type(exc).__name__ in WRITE_FORBIDDEN_ERRORS or is_paid_messages_required(exc) or is_topic_closed(exc)


def auto_leave_due(link: AccountChat, chat: Chat) -> bool:
    """Enough "write forbidden" errors in a row; channels without comments are never left (activity uses them)."""
    if chat.type == ChatType.CHANNEL and not chat.linked_chat_id:
        return False
    return (link.write_forbidden_errors or 0) >= get_settings().auto_leave_threshold


AUTO_LEAVE_BATCH = 50  # leave jobs queued per tick at most


async def due_auto_leaves(db: AsyncSession, limit: int = AUTO_LEAVE_BATCH) -> list[tuple[int, int]]:
    """(account, chat) pairs to leave now: the owner has auto-leave on and the account got "write forbidden" enough
    times there. Before, leaving was queued only at the moment of a failed send: a chat that had its strikes before the
    option was switched on, or that got no more sends (the campaign ended, another account took it), stayed for good.
    The worker looks every tick; the job re-reads Telegram's rights first, so a chat where writing is allowed again is
    kept. Channels without comments are never left; excluded chats were the owner's own choice and are not touched."""
    rows = await db.execute(
        select(AccountChat.account_id, AccountChat.chat_id)
        .join(TgAccount, TgAccount.id == AccountChat.account_id)
        .join(User, User.id == TgAccount.user_id)
        .join(Chat, Chat.id == AccountChat.chat_id)
        .where(
            User.auto_leave_forbidden_chats.is_(True),
            AccountChat.is_member.is_(True),
            AccountChat.is_excluded.is_(False),
            AccountChat.write_forbidden_errors >= get_settings().auto_leave_threshold,
            TgAccount.status.not_in([AccountStatus.DEAD, AccountStatus.DISCONNECTED]),
            ~((Chat.type == ChatType.CHANNEL) & Chat.linked_chat_id.is_(None)),
        )
        .order_by(AccountChat.account_id, AccountChat.chat_id)
        .limit(limit)
    )
    return [(account_id, chat_id) for account_id, chat_id in rows]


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
        elif peer_type is PeerChannel:
            if link.access_hash is not None:
                peer = InputChannel(real_id, link.access_hash)
            else:  # never synced with its hash: the session may still know the group
                try:
                    found = await client.get_input_entity(PeerChannel(real_id))
                except ValueError as exc:
                    raise LookupError(f"Cannot build a peer for chat {chat.tg_chat_id}: re-sync the account") from exc
                peer = InputChannel(real_id, found.access_hash)
            await client(LeaveChannelRequest(peer))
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
    verify_rights: bool = False,
) -> LeaveResult:
    """Leave one chat and record it (link: not a member, excluded from sending; event + audit). With `auto`,
    only when the owner enabled auto-leave and the chat qualifies. With `verify_rights` (the strikes came from our own
    check of stored rights, not from Telegram) the rights are read from Telegram first: if the account may write now,
    it stays and the counters start over. Commits."""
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
    if auto and verify_rights:
        from app.services.telegram.chats import live_rights  # chats imports a lot: not at the top

        try:
            rights = await live_rights(client, chat, link)
        except tg_errors.FloodWaitError:
            raise
        except _ALREADY_OUT:
            rights = {"send_text": False}  # it is out already: leaving is only a record
        except Exception as exc:  # noqa: BLE001 - not verified = not left; the next strike tries again
            log.info("Rights of chat %s not verified for account %s: %s", chat_id, account.id, exc)
            return LeaveResult("skipped", "NOT_VERIFIED")
        if rights is None:
            return LeaveResult("skipped", "NOT_VERIFIED")
        link.rights = rights
        if rights.get("send_text"):  # the stored rights were out of date
            link.write_forbidden_errors = link.consecutive_errors = 0
            await db.commit()
            return LeaveResult("skipped", "RIGHTS_OK")
    try:
        left = await leave(client, chat, link)
    except tg_errors.FloodWaitError:
        raise
    except (LookupError, tg_errors.RPCError) as exc:
        # Telegram refused (or the group cannot be addressed): before, the job just failed, the account stayed a
        # "member" and the problem hung forever. The user wanted to be done with the group: it is excluded from
        # sending (so the problem closes) and the reason is kept; leaving can be tried again from "Chats".
        if type(exc).__name__ in _DEAD_SESSION:
            raise
        code = (
            type(exc).__name__ if isinstance(exc, LookupError) else (getattr(exc, "message", "") or type(exc).__name__)
        )
        log.warning("Account %s could not leave chat %s: %s", account.id, chat_id, exc)
        link.is_excluded, link.excluded_reason = True, f"leave failed: {code}"[:255]
        link.excluded_at = datetime.now(UTC)
        await close_chat_problems(db, [(account.id, chat_id)], "excluded")
        await db.commit()
        return LeaveResult("failed", code)
    mark_left(db, account, chat, link, reason=reason, actor_user_id=actor_user_id, auto=auto)
    await close_chat_problems(db, [(account.id, chat_id)], "left")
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
