"""Auto-replies (ADR-038): which accounts answer, and one check of an account's unread private chats.

- An account answers while it is in a campaign with an auto-reply template that is ACTIVE or still sending (a one-time
  campaign is FINISHED right after planning, its sends go on for hours); the oldest such campaign wins.
- The worker's tick queues a check of each such account every AUTO_REPLY_SCAN_MIN..MAX seconds. A check reads the
  latest dialogs, answers people whose last message is older than the template's delay (a person-specific random value
  in its range, so replies come 1-5 minutes after, like a human), once per person and account, within the hourly and
  daily limits of the account.
- Not answered: bots, Telegram's service account, deleted users, the user's own accounts, people in the account's
  contacts (template option), dialogs where the last message is the account's own (someone already answered by hand).
- FloodWait / PeerFlood / a dead session are raised to the caller (the worker job): it pauses the account like sending.
"""

import asyncio
import contextlib
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import anthropic
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon import errors as tg_errors
from telethon.tl.custom.dialog import Dialog
from telethon.tl.functions.messages import SetTypingRequest
from telethon.tl.types import SendMessageTypingAction, User

from app.core.config import get_settings
from app.models import AutoReply, AutoReplyTemplate, Campaign, CampaignAccount, Post, Publication, TgAccount
from app.models.enums import (
    AccountStatus,
    AutoReplyMode,
    AutoReplyStatus,
    CampaignStatus,
    LimitKind,
    PublicationStatus,
)
from app.services.ai.generator import AiError, record_usage
from app.services.auto_reply.ai import compose_reply
from app.services.auto_reply.inbox import Inbox, PrivateChat
from app.services.billing.limits import BillingLimitError, check_limit
from app.services.interaction.messaging import send_typed, typing_seconds
from app.services.moderation.stopwords import find_in_content
from app.services.posting.formatting import entities_to_tl
from app.services.posting.validator import validate_post
from app.services.settings import account_limits
from app.services.telegram.accounts import DEAD_SESSION_ERRORS
from app.services.telegram.media_sender import MediaSender

log = logging.getLogger(__name__)

SERVICE_USER_ID = 777000  # Telegram's own notifications (login codes)
INCOMING_TEXT_MAX = 1000
STOP_ERRORS = (tg_errors.FloodWaitError, tg_errors.PeerFloodError, tg_errors.UserRestrictedError, *DEAD_SESSION_ERRORS)

Sleep = Callable[[float], Awaitable[None]]


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(slots=True, frozen=True)
class Assignment:
    account_id: int
    template_id: int
    campaign_id: int


async def assignments(db: AsyncSession) -> dict[int, Assignment]:
    """Accounts that answer now, with their template: working accounts of campaigns that have one and are active or
    still sending (a paused / stopped campaign has its waiting sends skipped, so it stops answering)."""
    sending = exists().where(
        Publication.campaign_id == Campaign.id,
        Publication.status.in_([PublicationStatus.PENDING, PublicationStatus.RETRY]),
    )
    rows = await db.execute(
        select(CampaignAccount.account_id, Campaign.auto_reply_template_id, Campaign.id)
        .join(Campaign, Campaign.id == CampaignAccount.campaign_id)
        .join(TgAccount, TgAccount.id == CampaignAccount.account_id)
        .where(
            or_(Campaign.status == CampaignStatus.ACTIVE, and_(Campaign.status == CampaignStatus.FINISHED, sending)),
            Campaign.auto_reply_template_id.is_not(None),
            TgAccount.status == AccountStatus.ACTIVE,
        )
        .order_by(Campaign.id)
    )
    found: dict[int, Assignment] = {}
    for account_id, template_id, campaign_id in rows:
        found.setdefault(account_id, Assignment(account_id, template_id, campaign_id))
    return found


def reply_delay(template: AutoReplyTemplate, account_id: int, peer_id: int) -> float:
    """Seconds after the person's message: random within the template's range, the same for every check."""
    rng = random.Random(f"{account_id}:{peer_id}")
    return rng.uniform(template.delay_min_seconds, template.delay_max_seconds)


@dataclass
class ScanResult:
    sent: int = 0
    skipped: int = 0
    failed: int = 0
    waiting: int = 0  # people whose delay has not passed yet
    stopped: str | None = None  # why the check ended early: LIMIT / AI error code
    codes: list[str] = field(default_factory=list)


async def _replies_since(db: AsyncSession, account_id: int, since: datetime) -> int:
    return (
        await db.scalar(
            select(func.count())
            .select_from(AutoReply)
            .where(
                AutoReply.account_id == account_id,
                AutoReply.status == AutoReplyStatus.SENT,
                AutoReply.created_at >= since,
            )
        )
        or 0
    )


async def room_left(db: AsyncSession, account_id: int, now: datetime) -> int:
    limits = await account_limits(db)  # the owner's values from the admin area over the `.env` defaults
    hour = limits["auto_reply_max_per_hour"] - await _replies_since(db, account_id, now - timedelta(hours=1))
    day = limits["auto_reply_max_per_day"] - await _replies_since(db, account_id, now - timedelta(days=1))
    return max(0, min(hour, day))


def _skip_person(user: User, template: AutoReplyTemplate, own: set[int], answered: set[int]) -> bool:
    return bool(
        user.bot
        or user.is_self
        or user.deleted
        or getattr(user, "support", False)
        or user.id == SERVICE_USER_ID
        or user.id in own
        or user.id in answered
        or (template.skip_contacts and user.contact)
    )


async def due_dialogs(
    db: AsyncSession,
    client: TelegramClient,
    account: TgAccount,
    template: AutoReplyTemplate,
    now: datetime,
    inbox: Inbox | None = None,
) -> tuple[list[Dialog | PrivateChat], list[User]]:
    """Unread private chats whose person may be answered now, and the people who still wait for their delay.
    Looks at the latest dialogs and, with an `inbox`, at everyone who wrote since the previous check."""
    own = set(await db.scalars(select(TgAccount.tg_user_id).where(TgAccount.user_id == account.user_id)))
    answered = set(await db.scalars(select(AutoReply.peer_tg_id).where(AutoReply.account_id == account.id)))
    dialogs: list[Dialog | PrivateChat] = list(await client.get_dialogs(limit=get_settings().auto_reply_dialogs))
    if inbox is not None:
        await inbox.collect(client)
        seen = {d.entity.id for d in dialogs if d.is_user and isinstance(d.entity, User)}
        dialogs += await inbox.chats(client, skip=seen)
    due: list[Dialog | PrivateChat] = []
    waiting: list[User] = []
    for dialog in dialogs:
        user = dialog.entity
        if not dialog.is_user or not dialog.unread_count or not isinstance(user, User):
            continue
        if _skip_person(user, template, own, answered):
            continue
        last = dialog.message
        if last is None or last.out or last.date is None:
            continue  # the account's own message is the last one: answered by hand
        if (now - last.date).total_seconds() < reply_delay(template, account.id, user.id):
            waiting.append(user)
            continue
        due.append(dialog)
    return due, waiting


async def _incoming(client: TelegramClient, user: User) -> list[str]:
    """The person's latest messages (oldest first) since the account's last own message."""
    texts: list[str] = []
    for message in await client.get_messages(user, limit=5):
        if message.out:
            break
        texts.append(message.message or "")
    return list(reversed(texts))


def _name(user: User) -> str | None:
    return " ".join(p for p in (user.first_name, user.last_name) if p) or None


async def _send_post(
    db: AsyncSession,
    client: TelegramClient,
    account: TgAccount,
    user: User,
    post: Post,
    sleep: Sleep,
    rng: random.Random,
) -> None:
    content = validate_post(post.text, post.entities, post.media, is_premium=account.is_premium, premium_fallback=True)
    if not content.ok:
        raise _Skip(content.errors[0].code)
    peer = await client.get_input_entity(user)
    await client(SetTypingRequest(peer, SendMessageTypingAction()))
    await sleep(typing_seconds(post.text or "", rng))
    entities = entities_to_tl(content.entities)
    if post.media:
        await MediaSender(db, client, account.id).send(peer, post.media, post.text, entities)
    else:
        await client.send_message(peer, post.text, formatting_entities=entities, link_preview=True)


class _Skip(Exception):
    """Not sent on purpose; the code goes to the journal."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


async def answer(
    db: AsyncSession,
    client: TelegramClient,
    account: TgAccount,
    template: AutoReplyTemplate,
    campaign_id: int | None,
    dialog: Dialog | PrivateChat,
    *,
    ai_client: anthropic.AsyncAnthropic | None = None,
    ai_semaphore: asyncio.Semaphore | None = None,
    sleep: Sleep = asyncio.sleep,
    rng: random.Random | None = None,
) -> AutoReplyStatus:
    """Answer one person and write the journal row (the person is never answered again by this account).
    FloodWait / PeerFlood / a dead session propagate; an AI failure propagates too (the person is tried later)."""
    rng = rng or random.Random()
    user: User = dialog.entity
    incoming = await _incoming(client, user)
    row = AutoReply(user_id=account.user_id, account_id=account.id, template_id=template.id, campaign_id=campaign_id,
                    peer_tg_id=user.id, peer_name=_name(user), peer_username=user.username,
                    incoming_text="\n".join(incoming)[:INCOMING_TEXT_MAX] or None)  # fmt: skip
    try:
        if template.mode == AutoReplyMode.TEXT:
            posts = [p for p in [await db.get(Post, i) for i in template.post_ids] if p is not None]
            if not posts:
                raise _Skip("NO_POST")
            post = rng.choice(posts)
            if await find_in_content(db, post.text, post.entities):
                raise _Skip("STOP_WORD")
            await client.send_read_acknowledge(user, max_id=dialog.message.id)
            await _send_post(db, client, account, user, post, sleep, rng)
            row.reply_text = post.text
        else:
            try:
                await check_limit(db, account.user_id, LimitKind.AI_GENERATIONS)
            except BillingLimitError as exc:
                raise _Skip(exc.code) from exc
            async with ai_semaphore or contextlib.nullcontext():
                text, usage, model = await compose_reply(
                    instruction=template.instruction or "",
                    about=template.about,
                    name=user.first_name,
                    incoming=incoming,
                    client=ai_client,
                )
            await record_usage(db, account.user_id, "auto_reply", model, usage)
            if await find_in_content(db, text, []):
                raise _Skip("STOP_WORD")
            await client.send_read_acknowledge(user, max_id=dialog.message.id)
            await send_typed(client, await client.get_input_entity(user), text, sleep=sleep, rng=rng)
            row.reply_text = text
        row.status = AutoReplyStatus.SENT
    except _Skip as exc:
        row.status, row.error_code = AutoReplyStatus.SKIPPED, exc.code
    except STOP_ERRORS:
        raise
    except tg_errors.RPCError as exc:  # privacy settings, the person blocked the account ...: not tried again
        log.info("Auto-reply of account %s to %s failed: %s", account.id, user.id, exc)
        row.status, row.error_code = AutoReplyStatus.FAILED, type(exc).__name__.removesuffix("Error").upper()[:64]
    db.add(row)
    await db.commit()
    return row.status


async def scan(
    db: AsyncSession,
    client: TelegramClient,
    account: TgAccount,
    template: AutoReplyTemplate,
    campaign_id: int | None,
    *,
    now: datetime | None = None,
    inbox: Inbox | None = None,
    ai_client: anthropic.AsyncAnthropic | None = None,
    ai_semaphore: asyncio.Semaphore | None = None,
    sleep: Sleep = asyncio.sleep,
    rng: random.Random | None = None,
) -> ScanResult:
    """One check of the account: answer the due people within the account's limits. With an `inbox` people who wrote
    since the previous check are found however far down the dialog list they are (inbox.py)."""
    now = now or _now()
    result = ScanResult()
    room = await room_left(db, account.id, now)
    if room <= 0:
        result.stopped = "LIMIT"
        return result  # the inbox is not read: its state stays, the people are found on a later check
    due, waiting = await due_dialogs(db, client, account, template, now, inbox)
    result.waiting = len(waiting)
    pending = {d.entity.id: d.entity for d in due}  # answered people leave it; the rest are watched for a later check
    try:
        await _answer_due(db, client, account, template, campaign_id, due, room, result, pending,
                          ai_client=ai_client, ai_semaphore=ai_semaphore, sleep=sleep, rng=rng)  # fmt: skip
    finally:
        if inbox is not None:
            await inbox.watch_only([*waiting, *pending.values()])
    return result


async def _answer_due(
    db: AsyncSession,
    client: TelegramClient,
    account: TgAccount,
    template: AutoReplyTemplate,
    campaign_id: int | None,
    due: list[Dialog | PrivateChat],
    room: int,
    result: ScanResult,
    pending: dict[int, User],
    **kwargs: Any,
) -> None:
    for dialog in due:
        if result.sent >= room:
            result.stopped = "LIMIT"
            break
        try:
            status = await answer(db, client, account, template, campaign_id, dialog, **kwargs)
        except AiError as exc:  # the AI is unavailable: these people are answered on a later check
            log.warning("Auto-reply AI failed for account %s: %s", account.id, exc.code)
            result.stopped = exc.code
            break
        pending.pop(dialog.entity.id, None)  # journalled: never answered again
        if status == AutoReplyStatus.SENT:
            result.sent += 1
        elif status == AutoReplyStatus.SKIPPED:
            result.skipped += 1
        else:
            result.failed += 1
