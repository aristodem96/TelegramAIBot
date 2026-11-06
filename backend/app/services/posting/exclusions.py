"""Per-account sending pool: exclude/include a chat, and chats suggested for exclusion (N errors in a row)."""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import AccountChat, Chat, TgAccount
from app.services.events import audit


class ExclusionError(Exception):
    pass


@dataclass
class Suggestion:
    account_id: int
    chat_id: int
    chat_title: str
    consecutive_errors: int
    last_error_at: datetime | None
    write_forbidden_errors: int = 0  # > 0: the account cannot write there -> the panel offers "Leave the group"


async def _link(db: AsyncSession, user_id: int, account_id: int, chat_id: int) -> AccountChat:
    link = await db.scalar(
        select(AccountChat)
        .join(TgAccount, TgAccount.id == AccountChat.account_id)
        .where(AccountChat.account_id == account_id, AccountChat.chat_id == chat_id, TgAccount.user_id == user_id)
    )
    if link is None:
        raise ExclusionError("Account is not linked to this chat")
    return link


async def exclude_chats(db: AsyncSession, user_id: int, pairs: list[tuple[int, int]], reason: str | None = None) -> int:
    """Exclude (account, chat) pairs from sending. Bulk-friendly. Caller commits."""
    now = datetime.now(UTC)
    for account_id, chat_id in pairs:
        link = await _link(db, user_id, account_id, chat_id)
        link.is_excluded = True
        link.excluded_reason = reason
        link.excluded_at = now
        audit(
            db, user_id, "chat.exclude", "account_chat", link.id, account_id=account_id, chat_id=chat_id, reason=reason
        )
    return len(pairs)


async def include_chats(db: AsyncSession, user_id: int, pairs: list[tuple[int, int]]) -> int:
    """Return pairs to the sending pool; the error streak starts from zero. Caller commits."""
    for account_id, chat_id in pairs:
        link = await _link(db, user_id, account_id, chat_id)
        link.is_excluded = False
        link.excluded_reason = None
        link.excluded_at = None
        link.consecutive_errors = 0
        audit(db, user_id, "chat.include", "account_chat", link.id, account_id=account_id, chat_id=chat_id)
    return len(pairs)


async def exclusion_suggestions(db: AsyncSession, user_id: int, threshold: int | None = None) -> list[Suggestion]:
    threshold = threshold or get_settings().exclusion_suggest_threshold
    rows = await db.execute(
        select(AccountChat, Chat)
        .join(Chat, Chat.id == AccountChat.chat_id)
        .join(TgAccount, TgAccount.id == AccountChat.account_id)
        .where(
            TgAccount.user_id == user_id,
            AccountChat.is_excluded.is_(False),
            AccountChat.consecutive_errors >= threshold,
        )
        .order_by(AccountChat.consecutive_errors.desc())
    )
    return [
        Suggestion(
            link.account_id,
            chat.id,
            chat.title,
            link.consecutive_errors,
            link.last_error_at,
            link.write_forbidden_errors or 0,
        )  # fmt: skip
        for link, chat in rows
    ]
