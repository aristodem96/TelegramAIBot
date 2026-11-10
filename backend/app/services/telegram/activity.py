"""Idle-time account activity (ADR-018): in the pause between two sends the account behaves like a person —
goes online, opens chats and channels, scrolls history, reads it piece by piece and views channel posts.

Runs as the ClientPool idle hook with a hard time budget: every request and every "reading" pause is started
only when it still fits before the deadline. Randomness and the clock are injected so tests are deterministic.
"""

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import select, update
from telethon import TelegramClient, utils
from telethon import errors as tg_errors
from telethon.tl.functions.account import UpdateStatusRequest
from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.functions.channels import ReadHistoryRequest as ChannelReadHistoryRequest
from telethon.tl.functions.messages import (
    GetFullChatRequest,
    GetHistoryRequest,
    GetMessagesViewsRequest,
    GetPeerDialogsRequest,
    ReadHistoryRequest,
    SendReactionRequest,
)
from telethon.tl.types import (
    InputChannel,
    InputDialogPeer,
    InputPeerChannel,
    InputPeerChat,
    Message,
    PeerChannel,
    PeerChat,
    ReactionEmoji,
    TypeInputPeer,
)

from app.core.config import get_settings
from app.db.session import SessionFactory
from app.models import AccountChat, Campaign, Chat, TgAccount
from app.models.enums import AccountEventType, AccountStatus, ActivityScope, ChatType
from app.services.events import account_event
from app.services.telegram.accounts import DEAD_SESSION_ERRORS
from app.services.telegram.errors import is_unexplained_bad_request
from app.services.telegram.reactions import (
    REACTIONS_NONE,
    ReactionLimiter,
    can_react_to,
    choose_reaction,
    parse_available,
)
from app.services.telegram.spam import FLOOD_SUFFIX, flood_needs_check

log = logging.getLogger(__name__)

CHATS_CACHE_TTL = 300.0  # seconds: the account's chat list is re-read from the DB this often
SAFETY_MARGIN = 1.0  # the session ends this long before the budget, so the send is never delayed
PEEK_CHATS = 10  # chats checked for unread messages with one GetPeerDialogs request
MAX_CHATS_PER_SESSION = 4
OWN_SHARE = 0.7  # part of the sample taken from the persona's own chats (ADR-037)


ACTIVITY_OFF_MARGIN = 60  # seconds on top of a FloodWait before the account's activity is back
PEER_FLOOD_OFF = 24 * 3600  # PeerFlood / spam block: no activity for a day
# Spam-blocked accounts often get a bare 400 BadRequest (a message Telethon does not know) instead of PeerFlood.
# This many such errors in one session are treated as a spam block.
SPAM_SUSPECT_LIMIT = 2
SPAM_ERRORS = (tg_errors.PeerFloodError, tg_errors.UserRestrictedError)
# Errors that end the whole session (everything else only skips a chat or a message).
STOP_ERRORS = (tg_errors.FloodWaitError, *SPAM_ERRORS, *DEAD_SESSION_ERRORS)


class _SpamSuspected(Exception):
    """Too many unexplained BadRequest errors in a session: the account is likely spam-blocked."""

    def __init__(self, error: BaseException) -> None:
        super().__init__(str(error))
        self.error = error


class ActivitySwitch:
    """Per-account "activity is off until ..." flag in Redis (after FloodWait / PeerFlood in activity).
    Sending is not affected: a limit hit by reading must not stop publications."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    @staticmethod
    def _key(account_id: int) -> str:
        return f"tg:activity_off:{account_id}"

    async def is_off(self, account_id: int) -> bool:
        return bool(await self._redis.exists(self._key(account_id)))

    async def turn_off(self, account_id: int, seconds: int) -> None:
        await self._redis.set(self._key(account_id), "1", ex=max(int(seconds), 1))


class _OutOfTime(Exception):
    """The next step does not fit into the budget: end the session."""


@dataclass(frozen=True)
class ActivityOptions:
    """Per-campaign settings of the activity (filled from the Campaign)."""

    scope: ActivityScope = ActivityScope.BOTH
    chat_ids: frozenset[int] = frozenset()  # Chat.id for scope=SELECTED
    exclude_chat_ids: frozenset[int] = frozenset()  # Chat.id: chats the campaign is writing to
    reaction_chance: int = 15  # % of looked-at messages that get a reaction
    # Account interaction browsing by persona (ADR-037): the account's own chats are opened first, posts on its
    # topics get likes more often and other posts less often. Empty = every chat and post alike.
    preferred_chat_ids: frozenset[int] = frozenset()
    topics: tuple[str, ...] = ()


def activity_options(campaign: Campaign | None) -> ActivityOptions | None:
    """Activity settings of the campaign; None when idle activity is off. The campaign's own chats are skipped."""
    if campaign is None or not campaign.idle_activity:
        return None
    return ActivityOptions(
        scope=campaign.activity_scope,
        chat_ids=frozenset(campaign.activity_chat_ids or ()),
        exclude_chat_ids=frozenset(t.chat_id for t in campaign.targets),
        reaction_chance=campaign.activity_reaction_chance,
    )


@dataclass(frozen=True)
class ActivityChat:
    chat_id: int  # Chat.id
    tg_chat_id: int  # marked peer id
    type: ChatType
    access_hash: int | None
    available_reactions: dict[str, Any] | None = None
    reactions_checked_at: datetime | None = None

    @property
    def is_broadcast(self) -> bool:
        return self.type == ChatType.CHANNEL

    def input_peer(self) -> TypeInputPeer:
        real_id, peer_type = utils.resolve_id(self.tg_chat_id)
        if peer_type is PeerChat:
            return InputPeerChat(chat_id=real_id)
        if peer_type is PeerChannel and self.access_hash is not None:
            return InputPeerChannel(channel_id=real_id, access_hash=self.access_hash)
        raise LookupError(f"Cannot build a peer for chat {self.tg_chat_id}")


@dataclass
class ActivityStats:
    chats: int = 0
    read: int = 0
    views: int = 0
    reactions: int = 0
    seconds: float = 0.0
    stopped_by: str | None = None  # error that ended the session early (e.g. FloodWaitError)
    chat_ids: list[int] = field(default_factory=list)


def in_scope(chat: ActivityChat, options: ActivityOptions) -> bool:
    if chat.chat_id in options.exclude_chat_ids:
        return False
    if options.scope == ActivityScope.SELECTED:
        return chat.chat_id in options.chat_ids
    if options.scope == ActivityScope.CHANNELS:
        return chat.is_broadcast
    if options.scope == ActivityScope.GROUPS:
        return not chat.is_broadcast
    return True


TOPIC_BOOST = 3  # a post on the account's topics: the chance is multiplied (up to TOPIC_CHANCE_MAX)
TOPIC_CHANCE_MAX = 60
OFF_TOPIC_DIVISOR = 2  # other posts, when the account has topics: liked half as often (never stops liking)


def reaction_chance(message: Message, options: ActivityOptions) -> float:
    """% chance to like this message: the base one, or by the persona's topics when it has them (ADR-037)."""
    base = options.reaction_chance
    if not options.topics:
        return base
    text = (message.message or "").lower()
    if any(topic in text for topic in options.topics):
        return max(base, min(base * TOPIC_BOOST, TOPIC_CHANCE_MAX))
    return base / OFF_TOPIC_DIVISOR


def reading_seconds(messages: Sequence[Message]) -> float:
    """How long a person looks at these messages: ~30 chars/s, media adds a bit, clamped to 1–8 s."""
    total = sum(0.4 + len(m.message or "") / 30 + (1.5 if m.media else 0) for m in messages)
    return min(max(total, 1.0), 8.0)


ChatsLoader = Callable[[int], Awaitable[list[ActivityChat]]]
ReactionsSaver = Callable[[int, dict[str, Any], datetime], Awaitable[None]]
EventsWriter = Callable[[int, list[tuple[AccountEventType, dict[str, Any]]]], Awaitable[None]]
# (account_id, trigger, delay seconds): ask the worker for a @SpamBot check
SpamReporter = Callable[[int, str, int], Awaitable[None]]


async def write_account_events(account_id: int, events: list[tuple[AccountEventType, dict[str, Any]]]) -> None:
    async with SessionFactory() as db:
        for type_, data in events:
            account_event(db, account_id, type_, **data)
        await db.commit()


async def load_account_chats(account_id: int) -> list[ActivityChat]:
    async with SessionFactory() as db:
        rows = await db.execute(
            select(
                Chat.id,
                Chat.tg_chat_id,
                Chat.type,
                AccountChat.access_hash,
                Chat.available_reactions,
                Chat.reactions_checked_at,
            )
            .join(AccountChat, AccountChat.chat_id == Chat.id)
            .where(AccountChat.account_id == account_id, AccountChat.is_member.is_(True))
        )
        return [ActivityChat(*row) for row in rows]


async def save_chat_reactions(chat_id: int, value: dict[str, Any], checked_at: datetime) -> None:
    async with SessionFactory() as db:
        await db.execute(
            update(Chat).where(Chat.id == chat_id).values(available_reactions=value, reactions_checked_at=checked_at)
        )
        await db.commit()


class ActivityRunner:
    def __init__(
        self,
        chats_loader: ChatsLoader = load_account_chats,
        rng: random.Random | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        limiter: ReactionLimiter | None = None,  # None: no reactions at all
        switch: ActivitySwitch | None = None,  # None: activity is never turned off after FloodWait (CLI)
        reactions_saver: ReactionsSaver = save_chat_reactions,
        events_writer: EventsWriter = write_account_events,
        spam_reporter: SpamReporter | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._load = chats_loader
        self._rng = rng or random.Random()
        self._clock = clock
        self._sleep = sleep
        self._limiter = limiter
        self._switch = switch
        self._save_reactions = reactions_saver
        self._write_events = events_writer
        self._report_spam = spam_reporter
        self._now = now
        self._cache: dict[int, tuple[float, list[ActivityChat]]] = {}
        # Chat.id -> (allowed reactions, checked at): fresher than the cached chat list.
        self._reactions: dict[int, tuple[dict[str, Any], datetime]] = {}

    async def __call__(
        self, client: TelegramClient, account: TgAccount, budget: float, options: ActivityOptions
    ) -> ActivityStats:
        return await self.run(client, account, budget, options)

    async def _chats(self, account_id: int) -> list[ActivityChat]:
        cached = self._cache.get(account_id)
        if cached and cached[0] > self._clock():
            return cached[1]
        chats = await self._load(account_id)
        self._cache[account_id] = (self._clock() + CHATS_CACHE_TTL, chats)
        return chats

    def known_reactions(self, chat: ActivityChat) -> dict[str, Any] | None:
        value, checked_at = self._reactions.get(chat.chat_id, (chat.available_reactions, chat.reactions_checked_at))
        ttl = timedelta(hours=get_settings().activity_reactions_ttl_hours)
        if value is None or checked_at is None or self._now() - checked_at > ttl:
            return None
        return value

    async def remember_reactions(self, chat: ActivityChat, value: dict[str, Any]) -> None:
        checked_at = self._now()
        self._reactions[chat.chat_id] = (value, checked_at)
        try:
            await self._save_reactions(chat.chat_id, value, checked_at)
        except Exception:
            log.exception("Cannot store reactions of chat %s", chat.chat_id)

    async def run(
        self, client: TelegramClient, account: TgAccount, budget: float, options: ActivityOptions
    ) -> ActivityStats:
        start = self._clock()
        session = _Session(self, client, start + budget - SAFETY_MARGIN, account, options)
        stats = session.stats
        if account.status != AccountStatus.ACTIVE:
            return stats
        if self._switch is not None and await self._switch.is_off(account.id):
            return stats
        chats = [c for c in await self._chats(account.id) if in_scope(c, options)]
        chats = [c for c in chats if c.type == ChatType.GROUP or c.access_hash]  # peer needs the access hash
        if not chats:
            return stats
        events: list[tuple[AccountEventType, dict[str, Any]]] = []
        try:
            await session.request(UpdateStatusRequest(offline=False))
            for chat, dialog in await session.pick_chats(chats):
                try:
                    await session.visit(chat, dialog)
                except STOP_ERRORS:
                    raise
                except tg_errors.RPCError as exc:  # no access anymore, private channel, ...: go to another chat
                    log.info("Activity of account %s in chat %s: %s", account.id, chat.tg_chat_id, exc)
                    session.note_error(exc)
        except _OutOfTime:
            pass
        except tg_errors.FloodWaitError as exc:
            stats.stopped_by = f"FloodWaitError:{exc.seconds}"
            log.warning("FloodWait %s s in idle activity of account %s", exc.seconds, account.id)
            events.append((AccountEventType.FLOOD_WAIT, {"seconds": exc.seconds, "during": "activity"}))
            await self._turn_off(account.id, exc.seconds + ACTIVITY_OFF_MARGIN)
            if flood_needs_check(exc.seconds):  # possible "mute": message SpamBot right away
                await self._spam_check(account.id, "activity" + FLOOD_SUFFIX)
        except SPAM_ERRORS as exc:
            stats.stopped_by = type(exc).__name__
            log.warning("%s in idle activity of account %s", type(exc).__name__, account.id)
            events.append((AccountEventType.ERROR, {"code": type(exc).__name__, "during": "activity"}))
            await self._turn_off(account.id, PEER_FLOOD_OFF)
            await self._spam_check(account.id)
        except _SpamSuspected as exc:
            stats.stopped_by = "SPAM_SUSPECTED"
            log.warning("Account %s is likely spam-blocked (%s), idle activity is off", account.id, exc.error)
            events.append(
                (
                    AccountEventType.ERROR,
                    {"code": "SPAM_SUSPECTED", "error": str(exc.error)[:200], "during": "activity"},
                )
            )
            await self._turn_off(account.id, PEER_FLOOD_OFF)
            await self._spam_check(account.id)
        stats.seconds = round(self._clock() - start, 1)
        log.info("Idle activity of account %s: %s", account.id, stats)
        if stats.chats or stats.stopped_by:
            data = {k: getattr(stats, k) for k in ("chats", "read", "views", "reactions", "seconds", "stopped_by")}
            events.insert(0, (AccountEventType.ACTIVITY, data | {"chat_ids": stats.chat_ids}))
        try:
            if events:
                await self._write_events(account.id, events)
        except Exception:
            log.exception("Cannot record activity events of account %s", account.id)
        return stats

    async def _spam_check(self, account_id: int, trigger: str = "activity", delay: int = 0) -> None:
        if self._report_spam is None:
            return
        try:
            await self._report_spam(account_id, trigger, delay)
        except Exception:
            log.exception("Cannot request a spam check of account %s", account_id)

    async def _turn_off(self, account_id: int, seconds: int) -> None:
        if self._switch is None:
            return
        try:
            await self._switch.turn_off(account_id, seconds)
        except Exception:
            log.exception("Cannot turn off activity of account %s", account_id)


@dataclass
class _Dialog:
    unread_count: int = 0
    read_inbox_max_id: int = 0


class _Session:
    """One activity session of one account; all requests go through `request` (pacing + budget)."""

    def __init__(
        self,
        runner: ActivityRunner,
        client: TelegramClient,
        deadline: float,
        account: TgAccount,
        options: ActivityOptions,
    ) -> None:
        self.r = runner
        self.client = client
        self.deadline = deadline
        self.account = account
        self.options = options
        self.stats = ActivityStats()
        self.settings = get_settings()
        self._last_request = -1e9
        self._bad_requests = 0
        self.reactions_on = runner._limiter is not None and options.reaction_chance > 0

    def note_error(self, exc: BaseException) -> None:
        """Count unexplained BadRequests; too many of them end the session as a likely spam block."""
        if is_unexplained_bad_request(exc):
            self._bad_requests += 1
            if self._bad_requests >= SPAM_SUSPECT_LIMIT:
                raise _SpamSuspected(exc) from exc

    def remaining(self) -> float:
        return self.deadline - self.r._clock()

    async def pause(self, seconds: float) -> None:
        if seconds > self.remaining():
            raise _OutOfTime
        await self.r._sleep(seconds)

    async def request(self, request):  # type: ignore[no-untyped-def]
        """Send with a human-like random gap after the previous request; never past the deadline."""
        gap = self.r._rng.uniform(self.settings.activity_step_delay_min, self.settings.activity_step_delay_max)
        wait = max(0.0, self._last_request + gap - self.r._clock())
        if wait + 0.5 > self.remaining():  # ~0.5 s for the request itself
            raise _OutOfTime
        if wait:
            await self.r._sleep(wait)
        try:
            return await self.client(request)
        finally:
            self._last_request = self.r._clock()

    async def pick_chats(self, chats: list[ActivityChat]) -> list[tuple[ActivityChat, _Dialog]]:
        """A few random chats, those with unread messages first (one GetPeerDialogs for all of them). The persona's
        own chats (ADR-037) take most places in the sample and go first; the others still get looked at."""
        own = [c for c in chats if c.chat_id in self.options.preferred_chat_ids]
        others = [c for c in chats if c.chat_id not in self.options.preferred_chat_ids]
        own_places = min(len(own), round(PEEK_CHATS * OWN_SHARE)) if own else 0
        sample = self.r._rng.sample(own, own_places)
        sample += self.r._rng.sample(others, min(len(others), PEEK_CHATS - len(sample)))
        dialogs: dict[int, _Dialog] = {}
        try:
            result = await self.request(GetPeerDialogsRequest([InputDialogPeer(c.input_peer()) for c in sample]))
        except STOP_ERRORS:
            raise
        except tg_errors.RPCError as exc:  # one inaccessible chat fails the whole request: go without unread info
            log.info("Activity: GetPeerDialogs failed: %s", exc)
            self.note_error(exc)
        else:
            for d in result.dialogs:
                dialogs[utils.get_peer_id(d.peer)] = _Dialog(d.unread_count, d.read_inbox_max_id)
        mine = self.options.preferred_chat_ids

        def order(c: ActivityChat) -> tuple[bool, bool]:  # own before others, unread before read; stable otherwise
            return c.chat_id not in mine, dialogs.get(c.tg_chat_id, _Dialog()).unread_count == 0

        count = self.r._rng.randint(1, MAX_CHATS_PER_SESSION)
        return [(c, dialogs.get(c.tg_chat_id, _Dialog())) for c in sorted(sample, key=order)[:count]]

    async def visit(self, chat: ActivityChat, dialog: _Dialog) -> None:
        """Open the chat, scroll the latest messages and read them in small portions, viewing channel posts."""
        peer = chat.input_peer()
        limit = self.r._rng.randint(self.settings.activity_history_min, self.settings.activity_history_max)
        history = await self.request(
            GetHistoryRequest(
                peer=peer, offset_id=0, offset_date=None, add_offset=0, limit=limit, max_id=0, min_id=0, hash=0
            )
        )
        self.stats.chats += 1
        self.stats.chat_ids.append(chat.chat_id)
        messages = sorted((m for m in history.messages if isinstance(m, Message)), key=lambda m: m.id)
        unread = [m for m in messages if m.id > dialog.read_inbox_max_id] if dialog.unread_count else []
        # With nothing new the account just looks at the last few messages.
        portion_source = unread or messages[-self.r._rng.randint(1, 3) :]
        reacted = False  # the previous message got a reaction: skip this one (never two in a row)
        while portion_source:
            size = self.r._rng.randint(2, 5)
            portion, portion_source = portion_source[:size], portion_source[size:]
            if chat.is_broadcast:
                await self.request(GetMessagesViewsRequest(peer=peer, id=[m.id for m in portion], increment=True))
                self.stats.views += len(portion)
            await self.pause(reading_seconds(portion))
            for message in portion:
                reacted = await self.maybe_react(chat, peer, message, previous_reacted=reacted)
            if unread:
                max_id = portion[-1].id
                if chat.type == ChatType.GROUP:
                    await self.request(ReadHistoryRequest(peer=peer, max_id=max_id))
                else:
                    await self.request(
                        ChannelReadHistoryRequest(InputChannel(peer.channel_id, peer.access_hash), max_id)
                    )
                self.stats.read += len(portion)

    async def available_reactions(self, chat: ActivityChat, peer: TypeInputPeer) -> dict[str, Any]:
        """Allowed reactions of the chat: from the cache, or one GetFullChat/GetFullChannel when it is stale."""
        known = self.r.known_reactions(chat)
        if known is not None:
            return known
        if isinstance(peer, InputPeerChat):
            full = await self.request(GetFullChatRequest(peer.chat_id))
        else:
            full = await self.request(GetFullChannelRequest(InputChannel(peer.channel_id, peer.access_hash)))
        value = parse_available(getattr(full.full_chat, "available_reactions", None))
        await self.r.remember_reactions(chat, value)
        return value

    async def maybe_react(
        self, chat: ActivityChat, peer: TypeInputPeer, message: Message, *, previous_reacted: bool
    ) -> bool:
        """Sometimes put a reaction: by chance, never on two messages in a row, within the account limits."""
        if not self.reactions_on or previous_reacted or not can_react_to(message, self.r._now()):
            return False
        if self.r._rng.random() * 100 >= reaction_chance(message, self.options):
            return False
        limiter = self.r._limiter
        assert limiter is not None
        if not await limiter.allow(self.account.id):
            self.reactions_on = False  # hour/day limit reached: only reading for the rest of the session
            return False
        available = await self.available_reactions(chat, peer)
        reaction = choose_reaction(self.r._rng, self.account.id, self.account.is_premium, available, message)
        if reaction is None:
            return False
        try:
            await self.request(
                SendReactionRequest(peer=peer, msg_id=message.id, reaction=[reaction], add_to_recent=True)
            )
        except STOP_ERRORS:
            raise
        except (tg_errors.ReactionInvalidError, tg_errors.ChatAdminRequiredError) as exc:
            log.info("Activity: reaction rejected in chat %s: %s", chat.tg_chat_id, type(exc).__name__)
            if isinstance(reaction, ReactionEmoji):  # an ordinary emoji is rejected: reactions are off in the chat
                await self.r.remember_reactions(chat, dict(REACTIONS_NONE))
            return False
        except tg_errors.RPCError as exc:  # message deleted, too many reactions on it, Premium required, ...
            log.info("Activity: reaction failed in chat %s: %s", chat.tg_chat_id, exc)
            self.note_error(exc)
            self.reactions_on = False  # no more reactions in this session after an unexpected failure
            return False
        await limiter.add(self.account.id)
        self.stats.reactions += 1
        return True
