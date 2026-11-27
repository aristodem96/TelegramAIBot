"""Activity check of chats (ADR-039): members and messages in the last 24 hours, measured by an account of the user
that is in the chat. Started by the user for chosen chats; the worker goes through them with pauses, the panel polls
the progress (kept in Redis for an hour) and reads the numbers from the chats themselves.

Supergroups and channels number their messages one by one, so messages of the last day = the newest message id minus
the id of the last message before "24 hours ago" (two light requests; deleted messages are counted too, so it is an
estimate). Basic groups share ids with the whole account, so their messages are listed (up to MAX_LISTED)."""

import asyncio
import json
import logging
import random
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon import errors as tg_errors
from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.functions.messages import GetFullChatRequest, GetHistoryRequest
from telethon.tl.types import InputChannel, InputPeerChat, Message

from app.models import AccountChat, Chat, TgAccount
from app.models.enums import AccountStatus, ChatType
from app.services.telegram.publisher import input_peer

log = logging.getLogger(__name__)

WINDOW = timedelta(hours=24)
MAX_LISTED = 1000  # basic groups: messages listed at most (enough to tell a live chat)
MAX_CHATS = 300  # chats in one check
PAUSE = (1.5, 3.5)  # seconds between two chats of one account
TTL = 3600  # the progress stays in Redis for an hour


def _now() -> datetime:
    return datetime.now(UTC)


async def _history(client: TelegramClient, peer: Any, *, limit: int, offset_date: datetime | None = None,
                   offset_id: int = 0) -> list[Message]:  # fmt: skip
    result = await client(GetHistoryRequest(peer=peer, offset_id=offset_id, offset_date=offset_date, add_offset=0,
                                            limit=limit, max_id=0, min_id=0, hash=0))  # fmt: skip
    return [m for m in result.messages if getattr(m, "date", None) is not None]


async def measure(client: TelegramClient, chat: Chat, link: AccountChat, now: datetime) -> tuple[int | None, int]:
    """(members, messages in the 24 hours before `now`) of one chat as seen by the account."""
    peer = input_peer(chat, link)
    since = now - WINDOW
    if isinstance(peer, InputPeerChat):
        full = await client(GetFullChatRequest(peer.chat_id))
        members = len(getattr(getattr(full.full_chat, "participants", None), "participants", []) or []) or None
    else:
        full = await client(GetFullChannelRequest(InputChannel(peer.channel_id, peer.access_hash)))
        members = full.full_chat.participants_count
    latest = await _history(client, peer, limit=1)
    if not latest or latest[0].date < since:
        return members, 0
    if chat.type != ChatType.GROUP:
        before = await _history(client, peer, limit=1, offset_date=since)
        return members, max(0, latest[0].id - (before[0].id if before else 0))
    count, offset_id = 0, 0
    while count < MAX_LISTED:
        page = await _history(client, peer, limit=100, offset_id=offset_id)
        fresh = [m for m in page if m.date >= since]
        count += len(fresh)
        if len(fresh) < len(page) or len(page) < 100:
            break
        offset_id = page[-1].id
    return members, min(count, MAX_LISTED)


# ---- a check of many chats ----


@dataclass
class CheckState:
    id: str
    user_id: int
    pairs: list[tuple[int, int]]  # (account_id, chat_id) to measure
    total: int
    done: int = 0
    failed: int = 0
    missing: list[int] = field(default_factory=list)  # chats no working account of the user is in
    errors: dict[str, int] = field(default_factory=dict)  # code -> chats
    finished: bool = False


class CheckStore:
    def __init__(self, redis: Any) -> None:
        self.redis = redis

    @staticmethod
    def _key(check_id: str) -> str:
        return f"chat_activity:{check_id}"

    async def save(self, state: CheckState) -> None:
        await self.redis.set(self._key(state.id), json.dumps(asdict(state)), ex=TTL)

    async def get(self, check_id: str) -> CheckState | None:
        raw = await self.redis.get(self._key(check_id))
        if raw is None:
            return None
        data = json.loads(raw)
        data["pairs"] = [tuple(p) for p in data["pairs"]]
        return CheckState(**data)

    async def update(self, check_id: str, change: Callable[[CheckState], None]) -> CheckState | None:
        """Read, change and save the progress as one step: the accounts of a check run side by side, each in the worker
        process of its account (ADR-068), and must not overwrite each other's counts."""
        async with self.redis.lock(f"{self._key(check_id)}:lock", timeout=10, blocking_timeout=10):
            state = await self.get(check_id)
            if state is not None:
                change(state)
                await self.save(state)
            return state


async def plan_check(db: AsyncSession, user_id: int, chat_ids: list[int]) -> CheckState:
    """Pick for each chat a working account of the user that is in it (the least loaded one, so the requests spread)."""
    ids = list(dict.fromkeys(chat_ids))[:MAX_CHATS]
    rows = (
        await db.execute(
            select(AccountChat.chat_id, AccountChat.account_id)
            .join(TgAccount, TgAccount.id == AccountChat.account_id)
            .where(
                TgAccount.user_id == user_id,
                TgAccount.status == AccountStatus.ACTIVE,
                AccountChat.chat_id.in_(ids),
                AccountChat.is_member.is_(True),
            )
            .order_by(AccountChat.chat_id, AccountChat.account_id)
        )
    ).all()
    members: dict[int, list[int]] = {}
    for chat_id, account_id in rows:
        members.setdefault(chat_id, []).append(account_id)
    load: dict[int, int] = {}
    pairs: list[tuple[int, int]] = []
    for chat_id in ids:
        candidates = members.get(chat_id)
        if not candidates:
            continue
        account_id = min(candidates, key=lambda a: load.get(a, 0))
        load[account_id] = load.get(account_id, 0) + 1
        pairs.append((account_id, chat_id))
    found = {chat_id for _, chat_id in pairs}
    return CheckState(id=uuid.uuid4().hex, user_id=user_id, pairs=pairs, total=len(pairs),
                      missing=[c for c in ids if c not in found], finished=not pairs)  # fmt: skip


async def run_account(
    db: AsyncSession,
    store: CheckStore,
    check_id: str,
    client: TelegramClient,
    account_id: int,
    chat_ids: list[int],
    *,
    sleep: Any = asyncio.sleep,
    rng: random.Random | None = None,
) -> None:
    """Measure the chats of one account and record the numbers on the chats. FloodWait / a dead session end the
    account's part (its remaining chats count as failed); another error fails one chat."""
    rng = rng or random.Random()
    for index, chat_id in enumerate(chat_ids):
        chat = await db.get(Chat, chat_id)
        link = await db.scalar(
            select(AccountChat).where(AccountChat.account_id == account_id, AccountChat.chat_id == chat_id)
        )
        code: str | None = None
        stop = False
        try:
            if chat is None or link is None:
                code = "NOT_FOUND"
            else:
                members, messages = await measure(client, chat, link, _now())
                if members is not None:
                    chat.members_count = members
                chat.messages_24h, chat.activity_checked_at = messages, _now()
                await db.commit()
        except tg_errors.FloodWaitError as exc:
            code, stop = "FLOOD_WAIT", True
            log.warning("Activity check of account %s: FloodWait %s s", account_id, exc.seconds)
        except (tg_errors.AuthKeyUnregisteredError, tg_errors.UserDeactivatedError, tg_errors.SessionRevokedError):
            code, stop = "ACCOUNT_DEAD", True
        except LookupError:
            code = "NO_ACCESS_HASH"
        except tg_errors.RPCError as exc:
            code = type(exc).__name__.removesuffix("Error").upper()[:40]
            log.info("Activity check of chat %s by account %s: %s", chat_id, account_id, exc)
        failed = len(chat_ids) - index if stop else int(code is not None)

        def record(state: CheckState, code: str | None = code, failed: int = failed) -> None:
            state.done += 0 if code else 1
            state.failed += failed
            if code:
                state.errors[code] = state.errors.get(code, 0) + failed
            state.finished = state.done + state.failed >= state.total

        await store.update(check_id, record)
        if stop:
            return
        if index < len(chat_ids) - 1:
            await sleep(rng.uniform(*PAUSE))
