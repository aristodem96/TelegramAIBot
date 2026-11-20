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
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient, utils
from telethon import errors as tg_errors
from telethon.tl.functions.channels import GetChannelRecommendationsRequest, GetFullChannelRequest
from telethon.tl.functions.contacts import SearchRequest
from telethon.tl.functions.messages import GetHistoryRequest
from telethon.tl.types import (
    Channel,
    InputChannel,
    InputPeerChannel,
    Message,
    MessageEntityTextUrl,
    PeerChannel,
    PeerUser,
)

from app.models import DiscoveryCandidate, DiscoverySearch
from app.models.enums import DiscoveryMode, DiscoveryStatus
from app.services.ai import discovery as ai
from app.services.ai.generator import AiError, Usage, record_usage
from app.services.telegram import discovery_cache as dc
from app.services.telegram.accounts import DEAD_SESSION_ERRORS
from app.services.telegram.discovery_cache import DiscoveryCache

log = logging.getLogger(__name__)

SEARCH_PAUSE = (2.0, 3.5)  # seconds between two searches of one account
HISTORY_PAUSE = (1.5, 3.0)
SAMPLE = 100  # messages read per group
MAX_CHANNEL_LOOKUPS = 15  # channels whose discussion group is looked up
MAX_MEASURED = 120  # groups whose history is read in one search
TITLE_RELEVANCE_MIN = 25  # broad mode: a group fits the topic at least this well to be shown
MEASURE_TITLE_FLOOR = 10  # below this by title alone a group is clearly off the topic: its history is not read
SNOWBALL_LOOKUPS = 10  # chats and channels mentioned in the good groups that are looked up (one request each)
REFS_PER_GROUP = 30  # mentioned usernames kept per group
HIDDEN_MAX = 100  # off-topic groups kept to show on request
WANT_GROUPS = 120  # a second wave of queries runs while fewer fitting groups than this (or the plan's limit) are found
WAVE_EXAMPLES = 12  # titles of the best groups the AI builds the second wave from
WAVE_BEST_MIN = 50  # a group is an example when it fits the topic at least this well
RECOMMEND_BELOW = 40  # fewer rated groups than this: look at the channels similar to the good ones
RECOMMEND_SEEDS = 3  # channels whose similar channels are asked
RECOMMEND_LOOKUPS = 10  # similar channels whose discussion group is looked up
SEED_RELEVANCE_MIN = 50  # a channel is a seed when its discussion group fits the topic at least this well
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
    channel_peer: tuple[int, int] | None = None  # (id, access_hash) of that channel, for its similar channels
    relevance: int = 0
    # measured
    measured: bool = False
    signals: "Signals | None" = None


@dataclass(slots=True)
class Brief:
    """What a search result tells about a channel or group, in a form the cache can keep."""

    id: int
    access_hash: int
    title: str
    username: str | None
    megagroup: bool
    broadcast: bool
    has_link: bool  # a channel with a discussion group
    join_request: bool
    bad: bool  # scam, fake or restricted
    send_banned: bool  # writing is forbidden for everybody by default
    slowmode: bool
    members: int | None


def public_username(c: Channel) -> str | None:
    if c.username:
        return c.username
    for u in c.usernames or []:
        if getattr(u, "active", False) and getattr(u, "username", None):
            return u.username
    return None


def brief(c: Channel) -> Brief:
    rights = c.default_banned_rights
    return Brief(
        id=c.id,
        access_hash=c.access_hash or 0,
        title=(c.title or "")[:255],
        username=public_username(c),
        megagroup=bool(c.megagroup),
        broadcast=bool(c.broadcast),
        has_link=bool(c.has_link),
        join_request=bool(c.join_request),
        bad=bool(c.scam or c.fake or c.restricted),
        send_banned=bool(rights and rights.send_messages),
        slowmode=bool(c.slowmode_enabled),
        members=c.participants_count,
    )


def _briefs(items: list[Any] | None) -> list[Brief] | None:
    """Cached dicts back to briefs; None (a miss) when anything in them is not as expected."""
    if items is None:
        return None
    try:
        return [Brief(**item) for item in items]
    except (TypeError, ValueError):
        return None


def reject_reason(b: Brief, min_members: int = 0) -> str | None:
    """Why a public supergroup is not offered (None: it is). Channels and private chats are not counted here."""
    if b.bad:
        return "restricted"  # scam, fake or restricted by Telegram
    if b.join_request:
        return "join_request"
    if b.send_banned:
        return "write_banned"
    if b.members is not None and b.members < min_members:
        return "small"
    return None


def as_candidate(c: Any, min_members: int = 0) -> Found | None:
    """A public supergroup we could join and write to, or None (channel, private, needs approval, read-only, scam)."""
    b = c if isinstance(c, Brief) else brief(c) if isinstance(c, Channel) else None
    if b is None or not b.megagroup or not b.username or reject_reason(b, min_members):
        return None
    return Found(
        tg_chat_id=utils.get_peer_id(PeerChannel(b.id)),
        username=b.username,
        title=(b.title or b.username)[:255],
        members=b.members,
        slowmode=b.slowmode,
        peer=InputPeerChannel(b.id, b.access_hash),
    )


@dataclass(slots=True)
class Collected:
    groups: dict[int, Found] = field(default_factory=dict)
    flood_seconds: int | None = None  # a FloodWait ended the search part early
    rejected: dict[int, str] = field(default_factory=dict)  # public supergroups not offered: chat id -> reason


def _is_seed_channel(b: Brief) -> bool:
    return b.broadcast and b.has_link and not b.bad


def _add_comments_group(groups: dict[int, Found], group: Found, channel: Brief) -> None:
    """Put a discussion group into the result, marked as the comments of its channel (also when found as a chat)."""
    found = groups.setdefault(group.tg_chat_id, group)
    found.channel_title = found.channel_title or channel.title
    found.channel_username = found.channel_username or channel.username
    found.channel_peer = found.channel_peer or (channel.id, channel.access_hash)


async def linked_group(client: TelegramClient, cache: DiscoveryCache, channel: Brief) -> tuple[Brief | None, bool]:
    """The discussion group of a channel and whether Telegram was asked (false: it came from the cache)."""
    cached = await cache.get("linked", str(channel.id))
    if isinstance(cached, dict) and "group" in cached:
        group = _briefs([cached["group"]]) if cached["group"] else []
        if group is not None:
            return (group[0] if group else None), False
    full = await client(GetFullChannelRequest(InputChannel(channel.id, channel.access_hash)))
    linked_id = getattr(full.full_chat, "linked_chat_id", None)
    linked = next((c for c in full.chats if getattr(c, "id", None) == linked_id and isinstance(c, Channel)), None)
    result = brief(linked) if linked is not None else None
    await cache.put("linked", str(channel.id), {"group": asdict(result) if result else None}, dc.LINKED_TTL)
    return result, True


async def collect(
    client: TelegramClient,
    queries: list[str],
    *,
    min_members: int = 0,
    on_progress: Callable[[int, int], Awaitable[None]] | None = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    rng: random.Random | None = None,
    cache: DiscoveryCache | None = None,
) -> Collected:
    """Run the queries; add the discussion groups of the biggest channels found. A FloodWait stops it, keeping what
    is found. Answers from the cache cost no request and no pause."""
    rng = rng or random.Random()
    cache = cache or DiscoveryCache(None, 0)
    out = Collected()
    channels: dict[int, Brief] = {}
    total = len(queries) + 1
    try:
        for index, query in enumerate(queries):
            briefs = _briefs(await cache.get("query", query))
            asked = briefs is None
            if briefs is None:
                found = await client(SearchRequest(q=query, limit=100))
                briefs = [brief(c) for c in found.chats if isinstance(c, Channel)]
                await cache.put("query", query, [asdict(b) for b in briefs], dc.QUERY_TTL)
            for b in briefs:
                candidate = as_candidate(b, min_members)
                if candidate:
                    out.groups.setdefault(candidate.tg_chat_id, candidate)
                elif _is_seed_channel(b):
                    channels[b.id] = b
                elif b.megagroup and b.username and (reason := reject_reason(b, min_members)):
                    out.rejected.setdefault(utils.get_peer_id(PeerChannel(b.id)), reason)
            if on_progress:
                await on_progress(index + 1, total)
            if asked:
                await sleep(rng.uniform(*SEARCH_PAUSE))
        biggest = sorted(channels.values(), key=lambda b: b.members or 0, reverse=True)
        for channel in biggest[:MAX_CHANNEL_LOOKUPS]:
            group, asked = await linked_group(client, cache, channel)
            candidate = as_candidate(group, min_members) if group is not None else None
            if candidate:
                _add_comments_group(out.groups, candidate, channel)
            if asked:
                await sleep(rng.uniform(*SEARCH_PAUSE))
        if on_progress:
            await on_progress(total, total)
    except tg_errors.FloodWaitError as exc:
        out.flood_seconds = int(exc.seconds)
        log.warning("Topic search: FloodWait %s s, keeping %s groups", exc.seconds, len(out.groups))
    return out


async def recommend(
    client: TelegramClient,
    seeds: list[Found],
    known: set[int],
    *,
    min_members: int = 0,
    cache: DiscoveryCache | None = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    rng: random.Random | None = None,
) -> tuple[list[Found], int | None]:
    """More groups from the channels Telegram calls similar to the seeds' channels: their discussion groups (and any
    supergroup among them). Returns (new groups, FloodWait seconds if one stopped it). A few requests only."""
    rng = rng or random.Random()
    cache = cache or DiscoveryCache(None, 0)
    out: list[Found] = []
    try:
        similar: dict[int, Brief] = {}
        for seed in seeds:
            if seed.channel_peer is None:
                continue
            channel_id, access_hash = seed.channel_peer
            briefs = _briefs(await cache.get("similar", str(channel_id)))
            asked = briefs is None
            if briefs is None:
                response = await client(GetChannelRecommendationsRequest(channel=InputChannel(channel_id, access_hash)))
                briefs = [brief(c) for c in response.chats if isinstance(c, Channel)]
                await cache.put("similar", str(channel_id), [asdict(b) for b in briefs], dc.SIMILAR_TTL)
            for b in briefs:
                if b.id != channel_id:
                    similar.setdefault(b.id, b)
            if asked:
                await sleep(rng.uniform(*SEARCH_PAUSE))
        for b in similar.values():  # a supergroup among them is a result by itself
            direct = as_candidate(b, min_members)
            if direct and direct.tg_chat_id not in known:
                known.add(direct.tg_chat_id)
                out.append(direct)
        channels = sorted(
            (b for b in similar.values() if _is_seed_channel(b)), key=lambda b: b.members or 0, reverse=True
        )
        for channel in channels[:RECOMMEND_LOOKUPS]:
            group, asked = await linked_group(client, cache, channel)
            candidate = as_candidate(group, min_members) if group is not None else None
            if candidate and candidate.tg_chat_id not in known:
                known.add(candidate.tg_chat_id)
                _add_comments_group({}, candidate, channel)
                out.append(candidate)
            if asked:
                await sleep(rng.uniform(*SEARCH_PAUSE))
    except tg_errors.FloodWaitError as exc:
        log.warning("Topic search: FloodWait %s s while looking at similar channels", exc.seconds)
        return out, int(exc.seconds)
    return out, None


async def lookup_username(client: TelegramClient, cache: DiscoveryCache, name: str) -> tuple[Brief | None, bool]:
    """The public chat or channel with this username, through the search (the same request as a topic query; one
    request, cached); None when it is a person, a bot or unknown. Returns (brief, whether Telegram was asked)."""
    briefs = _briefs(await cache.get("query", name))
    asked = briefs is None
    if briefs is None:
        found = await client(SearchRequest(q=name, limit=10))
        briefs = [brief(c) for c in found.chats if isinstance(c, Channel)]
        await cache.put("query", name, [asdict(b) for b in briefs], dc.QUERY_TTL)
    return next((b for b in briefs if (b.username or "").lower() == name), None), asked


async def snowball(
    client: TelegramClient,
    sources: list[Found],
    known: set[int],
    skip_names: set[str],
    *,
    min_members: int = 0,
    cache: DiscoveryCache | None = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    rng: random.Random | None = None,
) -> tuple[list[Found], int | None]:
    """New groups from what the good groups mention: chats and channels their messages forward from or link to (a
    niche's chats advertise each other). The names mentioned in most groups are looked up (`SNOWBALL_LOOKUPS`); a
    supergroup is a result, a channel gives its discussion group. Returns (new groups, FloodWait seconds if any)."""
    rng = rng or random.Random()
    cache = cache or DiscoveryCache(None, 0)
    counts: Counter[str] = Counter()
    forwarded: set[str] = set()
    for g in sources:
        refs = {r.removeprefix(FORWARD_MARK) for r in (g.signals.refs if g.signals else [])}
        forwarded |= {r.removeprefix(FORWARD_MARK) for r in (g.signals.refs if g.signals else [])
                      if r.startswith(FORWARD_MARK)}  # fmt: skip
        counts.update(refs - skip_names)
    # A name a single group mentions is mostly a person (an admin, a seller): only channels it forwards from, and names
    # that several good groups mention, are worth a request.
    worth = [(n, c) for n, c in counts.items() if n in forwarded or c >= 2]
    worth.sort(key=lambda item: (-item[1], item[0] not in forwarded))
    out: list[Found] = []
    try:
        for name, _ in worth[:SNOWBALL_LOOKUPS]:
            found, asked = await lookup_username(client, cache, name)
            if asked:
                await sleep(rng.uniform(*SEARCH_PAUSE))
            if found is None:
                continue
            direct = as_candidate(found, min_members)
            if direct is not None:
                if direct.tg_chat_id not in known:
                    known.add(direct.tg_chat_id)
                    out.append(direct)
                continue
            if not _is_seed_channel(found):
                continue
            group, asked = await linked_group(client, cache, found)
            candidate = as_candidate(group, min_members) if group is not None else None
            if candidate and candidate.tg_chat_id not in known:
                known.add(candidate.tg_chat_id)
                _add_comments_group({}, candidate, found)
                out.append(candidate)
            if asked:
                await sleep(rng.uniform(*SEARCH_PAUSE))
    except tg_errors.FloodWaitError as exc:
        log.warning("Topic search: FloodWait %s s while looking up mentioned chats", exc.seconds)
        return out, int(exc.seconds)
    return out, None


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
    refs: list[str] = field(default_factory=list)  # public chats and channels the messages mention or forward from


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


_REF = re.compile(r"(?:t\.me/|telegram\.me/|@)([A-Za-z][A-Za-z0-9_]{4,31})\b")
_NOT_REFS = {"joinchat", "addlist", "share", "proxy", "socks", "addstickers", "addemoji", "setlanguage", "boost"}


FORWARD_MARK = "^"  # a ref with this prefix is a channel the group forwards from (surely a chat, not a person)


def mentions(
    messages: list[Any], chats: dict[int, Any], own: str | None = None, users: dict[int, Any] | None = None
) -> list[str]:
    """Usernames of the public chats and channels the messages forward from (marked with `FORWARD_MARK`) or point to
    (t.me links, @names, hidden links), most frequent first, lower case. Bots, people known from the history and the
    group itself are left out; whether another name is a person, a chat or a channel is only known when looked up."""
    seen: Counter[str] = Counter()
    forwarded: set[str] = set()
    for m in messages:
        fwd = getattr(m, "fwd_from", None)
        source = getattr(fwd, "from_id", None)
        if isinstance(source, PeerChannel) and isinstance(chats.get(source.channel_id), Channel):
            name = public_username(chats[source.channel_id])
            if name:
                seen[name.lower()] += 1
                forwarded.add(name.lower())
        texts = [m.message or ""]
        texts += [e.url for e in (getattr(m, "entities", None) or []) if isinstance(e, MessageEntityTextUrl)]
        for text in texts:
            for name in _REF.findall(text):
                seen[name.lower()] += 1
    skip = {own.lower()} if own else set()
    skip |= {u.username.lower() for u in (users or {}).values() if getattr(u, "username", None)}
    names = [n for n, _ in seen.most_common() if n not in skip and n not in _NOT_REFS and not n.endswith("bot")]
    return [FORWARD_MARK + n if n in forwarded else n for n in names[:REFS_PER_GROUP]]


def analyze(
    messages: list[Any],
    users: dict[int, Any],
    now: datetime,
    *,
    chats: dict[int, Any] | None = None,
    own: str | None = None,
) -> Signals:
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
        refs=mentions(real, chats or {}, own, users),
    )


def signals_dump(s: Signals) -> dict[str, Any]:
    data = asdict(s)
    data["last_message_at"] = s.last_message_at.isoformat() if s.last_message_at else None
    return data


def signals_load(data: Any) -> Signals | None:
    """A cached entry back to `Signals`; None (a miss) when it is not as expected."""
    try:
        last = data.get("last_message_at")
        return Signals(**{**data, "last_message_at": datetime.fromisoformat(last) if last else None})
    except (AttributeError, TypeError, ValueError):
        return None


async def read_signals(
    client: TelegramClient, peer: InputPeerChannel, now: datetime, own: str | None = None
) -> Signals:
    result = await client(GetHistoryRequest(peer=peer, offset_id=0, offset_date=None, add_offset=0, limit=SAMPLE,
                                            max_id=0, min_id=0, hash=0))  # fmt: skip
    users = {u.id: u for u in getattr(result, "users", [])}
    chats = {c.id: c for c in getattr(result, "chats", [])}
    return analyze(list(result.messages), users, now, chats=chats, own=own)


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


@dataclass(frozen=True, slots=True)
class Mode:
    """What a search mode does (ADR-042). Precise stays close to the topic and is quick; broad goes wide."""

    relevance_min: int  # a group that fits the topic worse than this (by its messages when read) is not shown
    second_wave: bool  # new queries made from the titles of the best groups
    similar: bool  # the channels similar to the good ones
    measure_floor: int  # groups whose history is read: twice what the plan shows, at least this, at most the max
    measure_max: int


MODES = {
    DiscoveryMode.PRECISE: Mode(relevance_min=50, second_wave=False, similar=False, measure_floor=20, measure_max=60),
    DiscoveryMode.BROAD: Mode(relevance_min=TITLE_RELEVANCE_MIN, second_wave=True, similar=True, measure_floor=40,
                              measure_max=MAX_MEASURED),
}  # fmt: skip


@dataclass(slots=True)
class AiTools:
    """The AI steps; replaced in tests."""

    expand_queries: Callable[..., Awaitable[tuple[list[str], str, Usage, str]]] = ai.expand_queries
    score_relevance: Callable[..., Awaitable[tuple[dict[int, int], Usage, str]]] = ai.score_relevance
    more_queries: Callable[..., Awaitable[tuple[list[str], Usage, str]]] = ai.more_queries


class SearchFailed(Exception):
    def __init__(self, code: str, text: str = "", seconds: int | None = None) -> None:
        super().__init__(text or code)
        self.code = code
        self.text = text or code
        self.seconds = seconds  # FLOOD_WAIT: how long Telegram asked to wait


async def _progress(db: AsyncSession, search: DiscoverySearch, stage: str, done: int = 0, total: int = 0) -> None:
    search.stage, search.progress_done, search.progress_total = stage, done, total
    await db.commit()


async def _rate_batch(
    db: AsyncSession, search: DiscoverySearch, tools: AiTools, batch: list[Found], *, with_snippets: bool
) -> None:
    """Rate one batch. An answer that was cut off (too many groups for its token budget) is not an error: the batch
    is split in two and rated again."""
    payload = [
        {
            "id": i,
            "title": g.title,
            "username": g.username,
            "snippets": g.signals.snippets if with_snippets and g.signals else [],
        }
        for i, g in enumerate(batch)
    ]
    try:
        scores, usage, model = await tools.score_relevance(search.topic, payload)
    except AiError as exc:
        if exc.code == "AI_TRUNCATED" and len(batch) > 1:
            half = len(batch) // 2
            await _rate_batch(db, search, tools, batch[:half], with_snippets=with_snippets)
            await _rate_batch(db, search, tools, batch[half:], with_snippets=with_snippets)
            return
        raise
    await record_usage(db, search.user_id, ai.KIND, model, usage)
    for i, g in enumerate(batch):
        # By the messages a group can only gain: a fitting title stays enough to be shown (an ad-heavy sample makes the
        # AI judge a niche chat lower than its title does), and a vague title is lifted by what is written (ADR-060).
        g.relevance = max(g.relevance, scores.get(i, 0)) if with_snippets else scores.get(i, 0)


async def _relevance(
    db: AsyncSession, search: DiscoverySearch, tools: AiTools, groups: list[Found], *, with_snippets: bool
) -> None:
    size = BATCH_SNIPPETS if with_snippets else BATCH_TITLES
    for start in range(0, len(groups), size):
        await _rate_batch(db, search, tools, groups[start : start + size], with_snippets=with_snippets)


async def _second_wave(
    db: AsyncSession,
    client: TelegramClient,
    search: DiscoverySearch,
    tools: AiTools,
    collected: Collected,
    rated: list[Found],
    groups: list[Found],
    *,
    sleep: Callable[[float], Awaitable[Any]],
    rng: random.Random,
    cache: DiscoveryCache,
) -> None:
    """The first wave found too few groups: the AI makes NEW queries from the titles of the groups that fit best (the
    search gives ~10 chats a query, so different words are what finds more), and they are searched the same way.
    New groups are rated by title and join `groups` and `rated`. Nothing here is fatal for the first wave's result."""
    examples = [g.title for g in sorted(rated, key=lambda g: -g.relevance) if g.relevance >= WAVE_BEST_MIN]
    if not examples:
        return
    cached_more = await cache.get(
        "more", f"v2|{search.topic}", shared=True
    )  # v2: stays on the topic (ADR-060)  # the same topic: the same second wave
    if isinstance(cached_more, list) and all(isinstance(q, str) for q in cached_more):
        more_q = list(cached_more)
    else:
        try:
            more_q, usage, model = await tools.more_queries(search.topic, examples[:WAVE_EXAMPLES], search.queries)
            await record_usage(db, search.user_id, ai.KIND, model, usage)
            await cache.put("more", f"v2|{search.topic}", more_q, dc.KEYWORDS_TTL, shared=True)
        except AiError as exc:  # the first wave stays a usable result
            log.warning("Topic search %s: second wave not made: %s", search.id, exc.code)
            return
    known_queries = {q.lower() for q in search.queries}
    more_q = [q for q in more_q if q.lower() not in known_queries]
    if not more_q:
        return
    search.queries = [*search.queries, *more_q]

    async def on_more(done: int, total: int) -> None:
        await _progress(db, search, "more", done, total)

    await _progress(db, search, "more", 0, len(more_q) + 1)
    wave = await collect(
        client,
        more_q,
        min_members=search.min_members,
        on_progress=on_more,
        sleep=sleep,
        rng=rng,
        cache=cache,
    )
    fresh = [g for tg_id, g in wave.groups.items() if tg_id not in collected.groups]
    for g in fresh:
        collected.groups[g.tg_chat_id] = g
    collected.flood_seconds = wave.flood_seconds
    search.found_total += len(fresh)
    if fresh:
        try:
            await _relevance(db, search, tools, fresh, with_snippets=False)
        except AiError as exc:
            raise SearchFailed(exc.code, str(exc)) from exc
        groups += fresh
        rated += [g for g in fresh if g.relevance >= TITLE_RELEVANCE_MIN]


async def run_search(
    db: AsyncSession,
    client: TelegramClient,
    search: DiscoverySearch,
    *,
    tools: AiTools | None = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    rng: random.Random | None = None,
    now: Callable[[], datetime] = _now,
    cache: DiscoveryCache | None = None,
) -> Collected:
    """Do the search and store the candidates. Raises `SearchFailed` (nothing usable) — the caller records the error.
    A FloodWait during the search keeps what was found (`Collected.flood_seconds`). `search.mode` decides how wide it
    goes (`MODES`); `cache` saves requests (discovery_cache.py)."""
    tools = tools or AiTools()
    rng = rng or random.Random()
    cache = cache or DiscoveryCache(None, search.account_id)
    search_mode = DiscoveryMode(search.mode)
    mode = MODES[search_mode]
    search.status = DiscoveryStatus.RUNNING
    await _progress(db, search, "keywords")
    keywords_key = f"v2|{search_mode.value}|{search.topic}"  # v2: 20 precise queries with the niche's slang (ADR-060)
    cached = await cache.get("keywords", keywords_key, shared=True)  # the AI's queries for a topic: nothing personal
    if isinstance(cached, dict) and cached.get("queries") and cached.get("language"):
        queries, language = [str(q) for q in cached["queries"]], str(cached["language"])
    else:
        try:
            queries, language, usage, model = await tools.expand_queries(
                search.topic, mode=DiscoveryMode(search.mode).value
            )
        except AiError as exc:
            raise SearchFailed(exc.code, str(exc)) from exc
        await record_usage(db, search.user_id, ai.KIND, model, usage)
        await cache.put(
            "keywords", keywords_key, {"queries": queries, "language": language}, dc.KEYWORDS_TTL, shared=True
        )
    search.queries, search.language = queries, language

    async def on_progress(done: int, total: int) -> None:
        await _progress(db, search, "search", done, total)

    await _progress(db, search, "search", 0, len(queries) + 1)
    collected = await collect(
        client, queries, min_members=search.min_members, on_progress=on_progress, sleep=sleep, rng=rng, cache=cache
    )
    groups = list(collected.groups.values())
    if not groups:
        if collected.flood_seconds:
            raise SearchFailed(
                "FLOOD_WAIT", f"Telegram asked to wait {collected.flood_seconds} s", collected.flood_seconds
            )
        search.found_total = 0
        search.rejected = dict(Counter(collected.rejected.values()))
        search.stage, search.status, search.finished_at = "done", DiscoveryStatus.DONE, now()
        await db.commit()
        return collected
    search.found_total = len(groups)

    try:
        await _progress(db, search, "rating", 0, len(groups))
        await _relevance(db, search, tools, groups, with_snippets=False)
    except AiError as exc:
        raise SearchFailed(exc.code, str(exc)) from exc
    rated = [g for g in groups if g.relevance >= mode.relevance_min]
    want = min(search.results_limit or WANT_GROUPS, WANT_GROUPS)
    if mode.second_wave and len(rated) < want and not collected.flood_seconds:
        await _second_wave(db, client, search, tools, collected, rated, groups, sleep=sleep, rng=rng, cache=cache)
        rated = [g for g in groups if g.relevance >= mode.relevance_min]
    if mode.similar and len(rated) < RECOMMEND_BELOW and not collected.flood_seconds:
        # Few groups: ask for the channels similar to the ones whose discussion groups fit the topic.
        seeds = sorted(
            (g for g in rated if g.channel_peer and g.relevance >= SEED_RELEVANCE_MIN), key=lambda g: -g.relevance
        )
        if seeds:
            await _progress(db, search, "similar", 0, len(seeds[:RECOMMEND_SEEDS]))
            more, collected.flood_seconds = await recommend(
                client, seeds[:RECOMMEND_SEEDS], {g.tg_chat_id for g in groups}, min_members=search.min_members,
                cache=cache, sleep=sleep, rng=rng,
            )  # fmt: skip
            if more:
                try:
                    await _relevance(db, search, tools, more, with_snippets=False)
                except AiError as exc:
                    raise SearchFailed(exc.code, str(exc)) from exc
                search.found_total += len(more)
                groups += more
                rated += [g for g in more if g.relevance >= mode.relevance_min]
    # The title alone is a poor judge ("SMM чат" may be all about the topic): every group that is not clearly off the
    # topic is measured (up to the cap, best titles first) and judged again by its messages (ADR-060).
    cap = min(max((search.results_limit or 150) * 2, mode.measure_floor), mode.measure_max)
    to_measure = sorted(
        (g for g in groups if g.relevance >= MEASURE_TITLE_FLOOR), key=lambda g: (-g.relevance, -(g.members or 0))
    )[:cap]
    flood = collected.flood_seconds

    async def measure(batch: list[Found]) -> None:
        nonlocal flood
        await _progress(db, search, "measure", 0, len(batch))
        for index, group in enumerate(batch):
            if flood:
                break  # the account was asked to wait: the rest stay unmeasured
            cached_signals = signals_load(await cache.get("history", str(group.tg_chat_id)))
            if cached_signals is not None:  # read lately: no request, no pause
                group.signals, group.measured = cached_signals, True
                await _progress(db, search, "measure", index + 1, len(batch))
                continue
            try:
                group.signals = await read_signals(client, group.peer, now(), group.username)
                group.measured = True
                await cache.put("history", str(group.tg_chat_id), signals_dump(group.signals), dc.HISTORY_TTL)
            except tg_errors.FloodWaitError as exc:
                flood = int(exc.seconds)
                break
            except DEAD_SESSION_ERRORS as exc:
                raise SearchFailed("ACCOUNT_DEAD", type(exc).__name__) from exc
            except tg_errors.RPCError as exc:  # a group closed since the search: skip it
                log.info("Topic search: history of %s not read: %s", group.username, exc)
            await _progress(db, search, "measure", index + 1, len(batch))
            await sleep(rng.uniform(*HISTORY_PAUSE))

    async def rate_by_messages(batch: list[Found]) -> None:
        measured = [g for g in batch if g.measured]
        try:
            if measured:
                await _relevance(db, search, tools, measured, with_snippets=True)
        except AiError as exc:  # the title scores stay: still a usable list
            log.warning("Topic search %s: final rating failed: %s", search.id, exc.code)

    await measure(to_measure)
    await rate_by_messages(to_measure)

    # Snowball: the chats and channels the good groups mention or forward from.
    good = [g for g in to_measure if g.measured and g.relevance >= mode.relevance_min]
    if good and not flood:
        known = {g.tg_chat_id for g in groups}
        names = {g.username.lower() for g in groups} | {(g.channel_username or "").lower() for g in groups}
        await _progress(db, search, "mentions", 0, 0)
        extra, flood = await snowball(
            client, good, known, names, min_members=search.min_members, cache=cache, sleep=sleep, rng=rng
        )
        if extra:
            try:
                await _relevance(db, search, tools, extra, with_snippets=False)
            except AiError as exc:
                log.warning("Topic search %s: mentioned groups not rated: %s", search.id, exc.code)
                extra = []
            search.found_total += len(extra)
            groups += extra
            more_measure = [g for g in extra if g.relevance >= MEASURE_TITLE_FLOOR]
            await measure(more_measure)
            await rate_by_messages(more_measure)
    collected.flood_seconds = flood

    stamp = now()
    fitting = sorted(
        (g for g in groups if g.relevance >= mode.relevance_min),
        key=lambda g: final_score(g.relevance, g.signals, stamp),
        reverse=True,
    )
    ranked = fitting if search.results_limit is None else fitting[: search.results_limit]
    search.over_limit = len(fitting) - len(ranked)
    off_topic = sorted((g for g in groups if g.relevance < mode.relevance_min), key=lambda g: -g.relevance)
    off_topic = off_topic[: min(search.results_limit or HIDDEN_MAX, HIDDEN_MAX)]
    offered = {g.tg_chat_id for g in groups}
    search.rejected = dict(Counter(r for tg_id, r in collected.rejected.items() if tg_id not in offered))
    await db.execute(delete(DiscoveryCandidate).where(DiscoveryCandidate.search_id == search.id))
    for g, hidden in [*((g, None) for g in ranked), *((g, "off_topic") for g in off_topic)]:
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
                hidden_reason=hidden,
            )
        )
    if flood:  # a partial result: say so
        search.error_code, search.error_text = "FLOOD_WAIT", f"Telegram asked to wait {flood} s"
    search.stage, search.status, search.finished_at = "done", DiscoveryStatus.DONE, stamp
    search.progress_done = search.progress_total = len(ranked)
    await db.commit()
    return collected
