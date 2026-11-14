"""Topic group search (ADR-042): find public supergroups with an account of the user, read how alive each one is from
its public history (without joining), let the AI judge how well it fits the topic, keep the best ones.

Telegram facts checked live (2026-11-14): `contacts.Search` returns ~10 chats per query (queries with "chat" give
supergroups, plain words give channels); the history of a public supergroup is readable without joining; a channel's
discussion group comes with `GetFullChannel`. The account is protected: few requests, pauses, a FloodWait ends the
search part (what was found stays), nothing else of the account stops."""

import asyncio
import logging
import math
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient, utils
from telethon import errors as tg_errors
from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.functions.contacts import SearchRequest
from telethon.tl.functions.messages import GetHistoryRequest
from telethon.tl.types import Channel, InputPeerChannel, Message, PeerChannel, PeerUser

from app.models import DiscoveryCandidate, DiscoverySearch
from app.models.enums import DiscoveryStatus
from app.services.ai import discovery as ai
from app.services.ai.generator import AiError, Usage, record_usage
from app.services.telegram.accounts import DEAD_SESSION_ERRORS

log = logging.getLogger(__name__)

SEARCH_PAUSE = (2.0, 3.5)  # seconds between two searches of one account
HISTORY_PAUSE = (1.5, 3.0)
SAMPLE = 100  # messages read per group
MAX_CHANNEL_LOOKUPS = 15  # channels whose discussion group is looked up
MAX_MEASURED = 120  # groups whose history is read in one search
TITLE_RELEVANCE_MIN = 25  # groups below this by title alone are not measured
BATCH_TITLES = 40
BATCH_SNIPPETS = 20
FLOOD_KEY = "discovery:flood:{account_id}"


def _now() -> datetime:
    return datetime.now(UTC)


# ---- candidates ----


@dataclass(slots=True)
class Found:
    tg_chat_id: int
    username: str
    title: str
    members: int | None
    slowmode: bool
    peer: InputPeerChannel
    channel_title: str | None = None  # found as the comments group of this channel
    channel_username: str | None = None
    relevance: int = 0
    # measured
    measured: bool = False
    signals: "Signals | None" = None


def public_username(c: Channel) -> str | None:
    if c.username:
        return c.username
    for u in c.usernames or []:
        if getattr(u, "active", False) and getattr(u, "username", None):
            return u.username
    return None


def can_write_by_default(c: Channel) -> bool:
    rights = c.default_banned_rights
    return not (rights and rights.send_messages)


def as_candidate(c: Any, min_members: int = 0) -> Found | None:
    """A public supergroup we could join and write to, or None (channel, private, needs approval, read-only, scam)."""
    if not isinstance(c, Channel) or not c.megagroup:
        return None
    username = public_username(c)
    if (
        not username
        or c.join_request
        or c.scam
        or c.fake
        or c.restricted
        or not can_write_by_default(c)
        or (c.participants_count is not None and c.participants_count < min_members)
    ):
        return None
    return Found(
        tg_chat_id=utils.get_peer_id(PeerChannel(c.id)),
        username=username,
        title=(c.title or username)[:255],
        members=c.participants_count,
        slowmode=bool(c.slowmode_enabled),
        peer=InputPeerChannel(c.id, c.access_hash),
    )


@dataclass(slots=True)
class Collected:
    groups: dict[int, Found] = field(default_factory=dict)
    flood_seconds: int | None = None  # a FloodWait ended the search part early


async def collect(
    client: TelegramClient,
    queries: list[str],
    *,
    min_members: int = 0,
    on_progress: Callable[[int, int], Awaitable[None]] | None = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    rng: random.Random | None = None,
) -> Collected:
    """Run the queries; add the discussion groups of the biggest channels found. A FloodWait stops it, keeping what
    is found."""
    rng = rng or random.Random()
    out = Collected()
    channels: dict[int, Channel] = {}
    total = len(queries) + 1
    try:
        for index, query in enumerate(queries):
            found = await client(SearchRequest(q=query, limit=100))
            for chat in found.chats:
                candidate = as_candidate(chat, min_members)
                if candidate:
                    out.groups.setdefault(candidate.tg_chat_id, candidate)
                elif isinstance(chat, Channel) and chat.broadcast and chat.has_link and not chat.restricted:
                    channels[chat.id] = chat
            if on_progress:
                await on_progress(index + 1, total)
            await sleep(rng.uniform(*SEARCH_PAUSE))
        biggest = sorted(channels.values(), key=lambda c: c.participants_count or 0, reverse=True)
        for channel in biggest[:MAX_CHANNEL_LOOKUPS]:
            full = await client(GetFullChannelRequest(utils.get_input_channel(channel)))
            linked_id = getattr(full.full_chat, "linked_chat_id", None)
            linked = next((c for c in full.chats if getattr(c, "id", None) == linked_id), None)
            candidate = as_candidate(linked, min_members) if linked is not None else None
            if candidate:
                found = out.groups.setdefault(candidate.tg_chat_id, candidate)
                found.channel_title = found.channel_title or (channel.title or "")[:255]
                found.channel_username = found.channel_username or public_username(channel)
            await sleep(rng.uniform(*SEARCH_PAUSE))
        if on_progress:
            await on_progress(total, total)
    except tg_errors.FloodWaitError as exc:
        out.flood_seconds = int(exc.seconds)
        log.warning("Topic search: FloodWait %s s, keeping %s groups", exc.seconds, len(out.groups))
    return out


# ---- how alive a group is ----


@dataclass(slots=True)
class Signals:
    sample_size: int = 0
    messages_24h: int = 0  # per day, extrapolated when the sample does not reach back a day
    messages_7d: int = 0
    last_message_at: datetime | None = None
    authors: int = 0  # different people (anonymous admins and channels are not counted)
    known_senders: int = 0  # messages whose person is known
    bot_share: float = 0.0
    link_share: float = 0.0
    snippets: list[str] = field(default_factory=list)


def _rate(dates: list[datetime], now: datetime, window: timedelta) -> int:
    """Messages in the window: exact when the sample reaches back that far, else extrapolated from its span."""
    if not dates:
        return 0
    oldest = min(dates)
    inside = sum(1 for d in dates if d >= now - window)
    if oldest <= now - window:
        return inside
    span = max((now - oldest).total_seconds(), 3600.0)
    return min(int(len(dates) * window.total_seconds() / span), 9999)


def analyze(messages: list[Any], users: dict[int, Any], now: datetime) -> Signals:
    """Numbers from the newest messages of a group. Service messages are skipped."""
    real = [m for m in messages if isinstance(m, Message) and m.date is not None]
    if not real:
        return Signals()
    dates = [m.date for m in real]
    senders = [m.from_id.user_id for m in real if isinstance(m.from_id, PeerUser)]
    bots = sum(1 for uid in senders if getattr(users.get(uid), "bot", False))
    texts = [m.message for m in real if m.message]
    linked = sum(1 for t in texts if "http" in t or "t.me/" in t)
    return Signals(
        sample_size=len(real),
        messages_24h=_rate(dates, now, timedelta(hours=24)),
        messages_7d=_rate(dates, now, timedelta(days=7)),
        last_message_at=max(dates),
        authors=len(set(senders)),
        known_senders=len(senders),
        bot_share=round(bots / len(senders), 2) if senders else 0.0,
        link_share=round(linked / len(texts), 2) if texts else 0.0,
        snippets=[t for t in texts if len(t) > 3][:6],
    )


async def read_signals(client: TelegramClient, peer: InputPeerChannel, now: datetime) -> Signals:
    result = await client(GetHistoryRequest(peer=peer, offset_id=0, offset_date=None, add_offset=0, limit=SAMPLE,
                                            max_id=0, min_id=0, hash=0))  # fmt: skip
    users = {u.id: u for u in getattr(result, "users", [])}
    return analyze(list(result.messages), users, now)


def liveness(s: Signals, now: datetime) -> int:
    """0-100: how much people write there. A week of silence is 0; one voice, bots or links lower it."""
    if not s.sample_size or s.last_message_at is None or now - s.last_message_at > timedelta(days=7):
        return 0
    value = min(100.0, 100 * math.log1p(s.messages_24h) / math.log1p(60))  # 60 messages a day and up = 100
    if s.known_senders >= 20 and s.authors <= 2:
        value *= 0.3  # one or two voices
    if s.bot_share > 0.5 or s.link_share > 0.6:
        value *= 0.4  # bots / advertising
    return int(min(100, value))


def final_score(relevance: int, s: Signals | None, now: datetime) -> int:
    """Topic fit times liveness: a silent group cannot rank high however well it fits, and a busy off-topic one
    cannot either."""
    alive = liveness(s, now) if s is not None else 0
    return round(relevance * (0.25 + 0.75 * alive / 100))


# ---- the whole search ----


@dataclass(slots=True)
class AiTools:
    """The AI steps; replaced in tests."""

    expand_queries: Callable[..., Awaitable[tuple[list[str], str, Usage, str]]] = ai.expand_queries
    score_relevance: Callable[..., Awaitable[tuple[dict[int, int], Usage, str]]] = ai.score_relevance


class SearchFailed(Exception):
    def __init__(self, code: str, text: str = "", seconds: int | None = None) -> None:
        super().__init__(text or code)
        self.code = code
        self.text = text or code
        self.seconds = seconds  # FLOOD_WAIT: how long Telegram asked to wait


async def _progress(db: AsyncSession, search: DiscoverySearch, stage: str, done: int = 0, total: int = 0) -> None:
    search.stage, search.progress_done, search.progress_total = stage, done, total
    await db.commit()


async def _relevance(
    db: AsyncSession, search: DiscoverySearch, tools: AiTools, groups: list[Found], *, with_snippets: bool
) -> None:
    size = BATCH_SNIPPETS if with_snippets else BATCH_TITLES
    for start in range(0, len(groups), size):
        batch = groups[start : start + size]
        payload = [
            {
                "id": i,
                "title": g.title,
                "username": g.username,
                "snippets": g.signals.snippets if with_snippets and g.signals else [],
            }
            for i, g in enumerate(batch)
        ]
        scores, usage, model = await tools.score_relevance(search.topic, payload)
        await record_usage(db, search.user_id, ai.KIND, model, usage)
        for i, g in enumerate(batch):
            g.relevance = scores.get(i, 0)


async def run_search(
    db: AsyncSession,
    client: TelegramClient,
    search: DiscoverySearch,
    *,
    tools: AiTools | None = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    rng: random.Random | None = None,
    now: Callable[[], datetime] = _now,
) -> Collected:
    """Do the search and store the candidates. Raises `SearchFailed` (nothing usable) — the caller records the error.
    A FloodWait during the search keeps what was found (`Collected.flood_seconds`)."""
    tools = tools or AiTools()
    rng = rng or random.Random()
    search.status = DiscoveryStatus.RUNNING
    await _progress(db, search, "keywords")
    try:
        queries, language, usage, model = await tools.expand_queries(search.topic)
    except AiError as exc:
        raise SearchFailed(exc.code, str(exc)) from exc
    await record_usage(db, search.user_id, ai.KIND, model, usage)
    search.queries, search.language = queries, language

    async def on_progress(done: int, total: int) -> None:
        await _progress(db, search, "search", done, total)

    await _progress(db, search, "search", 0, len(queries) + 1)
    collected = await collect(
        client, queries, min_members=search.min_members, on_progress=on_progress, sleep=sleep, rng=rng
    )
    groups = list(collected.groups.values())
    if not groups:
        if collected.flood_seconds:
            raise SearchFailed(
                "FLOOD_WAIT", f"Telegram asked to wait {collected.flood_seconds} s", collected.flood_seconds
            )
        search.found_total = 0
        search.stage, search.status, search.finished_at = "done", DiscoveryStatus.DONE, now()
        await db.commit()
        return collected
    search.found_total = len(groups)

    try:
        await _progress(db, search, "rating", 0, len(groups))
        await _relevance(db, search, tools, groups, with_snippets=False)
    except AiError as exc:
        raise SearchFailed(exc.code, str(exc)) from exc
    cap = min(max((search.results_limit or 150) * 2, 40), MAX_MEASURED)
    groups = sorted(
        (g for g in groups if g.relevance >= TITLE_RELEVANCE_MIN), key=lambda g: (-g.relevance, -(g.members or 0))
    )[:cap]

    flood = collected.flood_seconds
    await _progress(db, search, "measure", 0, len(groups))
    for index, group in enumerate(groups):
        if flood:
            break  # the account was asked to wait: the rest stay unmeasured
        try:
            group.signals = await read_signals(client, group.peer, now())
            group.measured = True
        except tg_errors.FloodWaitError as exc:
            flood = int(exc.seconds)
            break
        except DEAD_SESSION_ERRORS as exc:
            raise SearchFailed("ACCOUNT_DEAD", type(exc).__name__) from exc
        except tg_errors.RPCError as exc:  # a group closed since the search: skip it
            log.info("Topic search: history of %s not read: %s", group.username, exc)
        await _progress(db, search, "measure", index + 1, len(groups))
        await sleep(rng.uniform(*HISTORY_PAUSE))
    collected.flood_seconds = flood

    measured = [g for g in groups if g.measured]
    try:
        if measured:
            await _relevance(db, search, tools, measured, with_snippets=True)
    except AiError as exc:  # the title scores stay: still a usable list
        log.warning("Topic search %s: final rating failed: %s", search.id, exc.code)

    stamp = now()
    ranked = sorted(groups, key=lambda g: final_score(g.relevance, g.signals, stamp), reverse=True)
    if search.results_limit is not None:
        ranked = ranked[: search.results_limit]
    await db.execute(delete(DiscoveryCandidate).where(DiscoveryCandidate.search_id == search.id))
    for g in ranked:
        s = g.signals or Signals()
        db.add(
            DiscoveryCandidate(
                search_id=search.id,
                tg_chat_id=g.tg_chat_id,
                username=g.username,
                title=g.title,
                members_count=g.members,
                slowmode=g.slowmode,
                channel_title=g.channel_title,
                channel_username=g.channel_username,
                relevance=g.relevance,
                score=final_score(g.relevance, g.signals, stamp),
                measured=g.measured,
                sample_size=s.sample_size,
                messages_24h=s.messages_24h,
                messages_7d=s.messages_7d,
                last_message_at=s.last_message_at,
                authors=s.authors,
                bot_share=s.bot_share,
                link_share=s.link_share,
            )
        )
    if flood:  # a partial result: say so
        search.error_code, search.error_text = "FLOOD_WAIT", f"Telegram asked to wait {flood} s"
    search.stage, search.status, search.finished_at = "done", DiscoveryStatus.DONE, stamp
    search.progress_done = search.progress_total = len(ranked)
    await db.commit()
    return collected
