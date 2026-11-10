import random
from datetime import UTC, datetime

import pytest
from telethon import errors as tg_errors
from telethon.tl import types as tl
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

from app.core.config import get_settings
from app.models import Campaign, CampaignTarget, TgAccount
from app.models.enums import AccountEventType, AccountStatus, ActivityScope, ChatType
from app.services.telegram.activity import (
    SAFETY_MARGIN,
    ActivityChat,
    ActivityOptions,
    ActivityRunner,
    ActivitySwitch,
    activity_options,
    in_scope,
    reaction_chance,
    reading_seconds,
)

NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)
CHANNEL = ActivityChat(chat_id=1, tg_chat_id=-1000000000101, type=ChatType.CHANNEL, access_hash=11)
SUPERGROUP = ActivityChat(chat_id=2, tg_chat_id=-1000000000102, type=ChatType.SUPERGROUP, access_hash=22)
GROUP = ActivityChat(chat_id=3, tg_chat_id=-103, type=ChatType.GROUP, access_hash=None)
NO_HASH = ActivityChat(chat_id=4, tg_chat_id=-1000000000104, type=ChatType.SUPERGROUP, access_hash=None)


class MaxRandom(random.Random):
    """Deterministic: ranges give their upper bound, gaps their lower bound, samples keep the order,
    random() gives 0 (every chance succeeds, the first weighted choice wins)."""

    def random(self):
        return 0.0

    def randint(self, a, b):
        return b

    def uniform(self, a, b):
        return a

    def sample(self, population, k, **kwargs):
        return list(population)[:k]


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.t += seconds


def msg(id_, peer, text="hello there", media=None):
    return tl.Message(id=id_, peer_id=peer, date=NOW, message=text, media=media)


def peer_of(chat: ActivityChat):
    return tl.PeerChat(-chat.tg_chat_id) if chat.type == ChatType.GROUP else tl.PeerChannel(-chat.tg_chat_id - 10**12)


def dialog(chat: ActivityChat, unread: int, read_max: int):
    return tl.Dialog(peer=peer_of(chat), top_message=0, read_inbox_max_id=read_max, read_outbox_max_id=0,
                     unread_count=unread, unread_mentions_count=0, unread_reactions_count=0, unread_poll_votes_count=0,
                     notify_settings=tl.PeerNotifySettings())  # fmt: skip


class FakeClient:
    def __init__(self, clock: Clock, history: dict, dialogs: list, errors: dict | None = None, full=None) -> None:
        self.full = full
        self.clock = clock
        self.history = history  # tg_chat_id -> list[Message] | exception
        self.dialogs = dialogs
        self.errors = errors or {}  # request type -> exception
        self.requests: list[tuple[float, object]] = []

    async def __call__(self, request):
        self.requests.append((self.clock.t, request))
        self.clock.t += 0.2
        if type(request) in self.errors:
            raise self.errors[type(request)]
        if isinstance(request, GetPeerDialogsRequest):
            return tl.messages.PeerDialogs(dialogs=self.dialogs, messages=[], chats=[], users=[], state=None)
        if isinstance(request, GetHistoryRequest):
            peer = request.peer
            key = -peer.chat_id if isinstance(peer, tl.InputPeerChat) else -(10**12) - peer.channel_id
            value = self.history[key]
            if isinstance(value, BaseException):
                raise value
            return tl.messages.Messages(messages=list(reversed(value)), topics=[], chats=[], users=[])
        if isinstance(request, GetFullChannelRequest | GetFullChatRequest):
            return tl.messages.ChatFull(full_chat=self.full, chats=[], users=[])
        return True

    def sent(self, type_):
        return [r for _, r in self.requests if isinstance(r, type_)]


async def no_events(account_id, events):
    pass


def runner(chats, clock, limiter=None, saved=None, switch=None, events=None):
    async def loader(account_id):
        return chats

    async def saver(chat_id, value, checked_at):
        if saved is not None:
            saved.append((chat_id, value))

    async def writer(account_id, items):
        if events is not None:
            events.extend((account_id, t, d) for t, d in items)

    return ActivityRunner(loader, rng=MaxRandom(), clock=clock, sleep=clock.sleep, limiter=limiter, switch=switch,
                          reactions_saver=saver, events_writer=writer, now=lambda: NOW)  # fmt: skip


class FakeLimiter:
    def __init__(self, limit=100):
        self.limit = limit
        self.used = 0

    async def allow(self, account_id):
        return self.used < self.limit

    async def add(self, account_id):
        self.used += 1


ACCOUNT = TgAccount(id=1, status=AccountStatus.ACTIVE)


def test_scope_filters() -> None:
    both = ActivityOptions()
    assert all(in_scope(c, both) for c in (CHANNEL, SUPERGROUP, GROUP))
    assert [in_scope(c, ActivityOptions(scope=ActivityScope.CHANNELS)) for c in (CHANNEL, GROUP)] == [True, False]
    assert [in_scope(c, ActivityOptions(scope=ActivityScope.GROUPS)) for c in (CHANNEL, GROUP)] == [False, True]
    selected = ActivityOptions(scope=ActivityScope.SELECTED, chat_ids=frozenset({2}))
    assert [in_scope(c, selected) for c in (CHANNEL, SUPERGROUP)] == [False, True]
    assert not in_scope(CHANNEL, ActivityOptions(exclude_chat_ids=frozenset({1})))


def test_reading_time_is_clamped() -> None:
    peer = tl.PeerChannel(1)
    assert reading_seconds([msg(1, peer, "")]) == 1.0
    assert reading_seconds([msg(i, peer, "x" * 300) for i in range(5)]) == 8.0
    assert 2.0 < reading_seconds([msg(1, peer, "x" * 60, media=tl.MessageMediaPhoto())]) < 4.0


async def test_reads_unread_channel_posts_with_views() -> None:
    clock = Clock()
    peer = peer_of(CHANNEL)
    posts = [msg(i, peer) for i in range(1, 11)]  # ids 1..10, read up to 4
    client = FakeClient(clock, {CHANNEL.tg_chat_id: posts}, [dialog(CHANNEL, 6, 4)])
    stats = await runner([CHANNEL], clock).run(client, ACCOUNT, 60, ActivityOptions())

    assert isinstance(client.requests[0][1], UpdateStatusRequest) and client.requests[0][1].offline is False
    views = client.sent(GetMessagesViewsRequest)
    assert [v.id for v in views] == [[5, 6, 7, 8, 9], [10]] and all(v.increment for v in views)
    reads = client.sent(ChannelReadHistoryRequest)
    assert [r.max_id for r in reads] == [9, 10]  # read gradually, portion by portion
    assert stats.chats == 1 and stats.read == 6 and stats.views == 6 and stats.stopped_by is None
    gaps = [b - a for (a, _), (b, _) in zip(client.requests, client.requests[1:], strict=False)]
    assert min(gaps) >= get_settings().activity_step_delay_min  # never faster than the step delay


async def test_nothing_unread_only_looks_without_marking_read() -> None:
    clock = Clock()
    peer = peer_of(GROUP)
    client = FakeClient(clock, {GROUP.tg_chat_id: [msg(i, peer) for i in range(1, 6)]}, [dialog(GROUP, 0, 5)])
    stats = await runner([GROUP], clock).run(client, ACCOUNT, 60, ActivityOptions())
    assert stats.chats == 1 and stats.read == 0 and stats.views == 0
    assert not client.sent(ReadHistoryRequest) and not client.sent(GetMessagesViewsRequest)


async def test_basic_group_uses_messages_read_history() -> None:
    clock = Clock()
    peer = peer_of(GROUP)
    client = FakeClient(clock, {GROUP.tg_chat_id: [msg(i, peer) for i in range(1, 4)]}, [dialog(GROUP, 2, 1)])
    stats = await runner([GROUP], clock).run(client, ACCOUNT, 60, ActivityOptions())
    assert [r.max_id for r in client.sent(ReadHistoryRequest)] == [3] and stats.read == 2


@pytest.mark.parametrize("budget", [3, 6, 10, 25])
async def test_session_fits_into_budget(budget: float) -> None:
    clock = Clock()
    history = {c.tg_chat_id: [msg(i, peer_of(c), "x" * 120) for i in range(1, 21)] for c in (CHANNEL, SUPERGROUP)}
    client = FakeClient(clock, history, [dialog(CHANNEL, 20, 0), dialog(SUPERGROUP, 20, 0)])
    await runner([CHANNEL, SUPERGROUP], clock).run(client, ACCOUNT, budget, ActivityOptions())
    assert clock.t <= budget - SAFETY_MARGIN + 0.2  # the last request may take its own ~0.2 s


async def test_chat_error_moves_to_next_chat_and_skips_chats_without_hash() -> None:
    clock = Clock()
    history = {
        CHANNEL.tg_chat_id: tg_errors.ChannelPrivateError(None),
        SUPERGROUP.tg_chat_id: [msg(1, peer_of(SUPERGROUP))],
    }
    client = FakeClient(clock, history, [dialog(SUPERGROUP, 1, 0)])
    stats = await runner([NO_HASH, CHANNEL, SUPERGROUP], clock).run(client, ACCOUNT, 60, ActivityOptions())
    assert stats.chats == 1 and stats.chat_ids == [SUPERGROUP.chat_id] and stats.read == 1
    assert len(client.sent(GetPeerDialogsRequest)[0].peers) == 2  # NO_HASH was not even considered


class FakeSwitch:
    def __init__(self, off=False):
        self.off = off
        self.turned_off: list[tuple[int, int]] = []

    async def is_off(self, account_id):
        return self.off

    async def turn_off(self, account_id, seconds):
        self.turned_off.append((account_id, seconds))


async def test_flood_wait_stops_the_session_and_turns_activity_off() -> None:
    clock = Clock()
    flood = tg_errors.FloodWaitError(None, capture=30)
    client = FakeClient(clock, {CHANNEL.tg_chat_id: []}, [], errors={GetHistoryRequest: flood})
    switch, events = FakeSwitch(), []
    stats = await runner([CHANNEL], clock, switch=switch, events=events).run(client, ACCOUNT, 60, ActivityOptions())
    assert stats.stopped_by == "FloodWaitError:30" and len(client.sent(GetHistoryRequest)) == 1
    assert switch.turned_off == [(1, 90)]  # 30 s + margin
    assert [t for _, t, _ in events] == [AccountEventType.ACTIVITY, AccountEventType.FLOOD_WAIT]
    assert events[1][2] == {"seconds": 30, "during": "activity"}


async def test_peer_flood_in_reaction_turns_activity_off_for_a_day() -> None:
    r, client, _, _ = reacting_setup(cached={"type": "all", "custom": False},
                                     errors={SendReactionRequest: tg_errors.PeerFloodError(None)})  # fmt: skip
    switch, events = FakeSwitch(), []
    r._switch, r._write_events = switch, lambda account_id, items: _collect(events, items)
    stats = await r.run(client, ACCOUNT, 120, ActivityOptions(reaction_chance=100))
    assert stats.stopped_by == "PeerFloodError" and switch.turned_off == [(1, 24 * 3600)]
    assert len(client.sent(SendReactionRequest)) == 1 and not client.sent(ChannelReadHistoryRequest)
    assert [t for t, _ in events] == [AccountEventType.ACTIVITY, AccountEventType.ERROR]


async def _collect(events, items):
    events.extend(items)


async def test_activity_off_skips_session_and_session_event_is_written() -> None:
    clock = Clock()
    peer = peer_of(CHANNEL)
    client = FakeClient(clock, {CHANNEL.tg_chat_id: [msg(1, peer)]}, [dialog(CHANNEL, 1, 0)])
    events = []
    await runner([CHANNEL], clock, switch=FakeSwitch(off=True), events=events).run(
        client, ACCOUNT, 60, ActivityOptions()
    )
    assert client.requests == [] and events == []
    await runner([CHANNEL], clock, switch=FakeSwitch(), events=events).run(client, ACCOUNT, 60, ActivityOptions())
    ((account_id, type_, data),) = events
    assert account_id == 1 and type_ == AccountEventType.ACTIVITY
    assert data | {"seconds": 0} == {"chats": 1, "read": 1, "views": 1, "reactions": 0, "seconds": 0,
                                     "stopped_by": None, "chat_ids": [1]}  # fmt: skip


async def test_activity_switch_in_redis() -> None:
    from redis.asyncio import Redis

    redis = Redis.from_url("redis://localhost:6379/15")
    try:
        await redis.ping()
    except Exception:
        pytest.skip("Redis is not running")
    switch = ActivitySwitch(redis)
    await redis.delete("tg:activity_off:9")
    assert not await switch.is_off(9)
    await switch.turn_off(9, 2)
    assert await switch.is_off(9) and 0 < await redis.ttl("tg:activity_off:9") <= 2
    await redis.delete("tg:activity_off:9")
    await redis.aclose()


async def test_dead_session_error_propagates() -> None:
    clock = Clock()
    client = FakeClient(clock, {CHANNEL.tg_chat_id: tg_errors.AuthKeyUnregisteredError(None)}, [])
    with pytest.raises(tg_errors.AuthKeyUnregisteredError):
        await runner([CHANNEL], clock).run(client, ACCOUNT, 60, ActivityOptions())


async def test_inactive_account_or_no_chats_does_nothing() -> None:
    clock = Clock()
    client = FakeClient(clock, {}, [])
    paused = TgAccount(id=2, status=AccountStatus.PAUSED)
    await runner([CHANNEL], clock).run(client, paused, 60, ActivityOptions())
    await runner([CHANNEL], clock).run(client, ACCOUNT, 60, ActivityOptions(scope=ActivityScope.GROUPS))
    assert client.requests == []


async def test_chat_list_is_cached() -> None:
    clock = Clock()
    loads = []

    async def loader(account_id):
        loads.append(account_id)
        return []

    r = ActivityRunner(loader, rng=MaxRandom(), clock=clock, sleep=clock.sleep, events_writer=no_events)
    client = FakeClient(clock, {}, [])
    await r.run(client, ACCOUNT, 60, ActivityOptions())
    await r.run(client, ACCOUNT, 60, ActivityOptions())
    clock.t += 301
    await r.run(client, ACCOUNT, 60, ActivityOptions())
    assert loads == [1, 1]


async def test_peer_dialogs_error_falls_back_to_looking() -> None:
    clock = Clock()
    peer = peer_of(CHANNEL)
    errors = {GetPeerDialogsRequest: tg_errors.ChannelPrivateError(None)}
    client = FakeClient(clock, {CHANNEL.tg_chat_id: [msg(i, peer) for i in range(1, 6)]}, [], errors=errors)
    stats = await runner([CHANNEL], clock).run(client, ACCOUNT, 60, ActivityOptions())
    assert stats.chats == 1 and stats.read == 0 and stats.views == 3  # no unread info: only views the last posts


def channel_full(reactions):
    return tl.ChannelFull(
        id=101, about="", read_inbox_max_id=0, read_outbox_max_id=0, unread_count=0, chat_photo=tl.PhotoEmpty(id=0),
        notify_settings=tl.PeerNotifySettings(), exported_invite=None, bot_info=[], pts=0,
        available_reactions=reactions,
    )  # fmt: skip


def reacting_setup(cached=None, full_reactions=None, errors=None, limit=100):
    clock = Clock()
    peer = peer_of(CHANNEL)
    chat = ActivityChat(CHANNEL.chat_id, CHANNEL.tg_chat_id, CHANNEL.type, CHANNEL.access_hash,
                        available_reactions=cached, reactions_checked_at=NOW if cached else None)  # fmt: skip
    posts = [msg(i, peer) for i in range(1, 7)]
    client = FakeClient(clock, {CHANNEL.tg_chat_id: posts}, [dialog(CHANNEL, 6, 0)], errors=errors,
                        full=channel_full(full_reactions))  # fmt: skip
    saved: list = []
    limiter = FakeLimiter(limit)
    return runner([chat], clock, limiter, saved), client, saved, limiter


async def test_reactions_never_in_a_row_and_counted() -> None:
    r, client, saved, limiter = reacting_setup(cached={"type": "all", "custom": False})
    stats = await r.run(client, ACCOUNT, 120, ActivityOptions(reaction_chance=100))
    sent = client.sent(SendReactionRequest)
    assert [s.msg_id for s in sent] == [1, 3, 5]  # portions [1..5], [6]: never two messages in a row
    assert all(isinstance(s.reaction[0], tl.ReactionEmoji) for s in sent)
    assert stats.reactions == 3 and limiter.used == 3
    assert not client.sent(GetFullChannelRequest) and saved == []  # fresh cache: no extra request


async def test_stale_cache_fetches_and_stores_chat_reactions() -> None:
    r, client, saved, _ = reacting_setup(full_reactions=tl.ChatReactionsNone())
    stats = await r.run(client, ACCOUNT, 120, ActivityOptions(reaction_chance=100))
    assert len(client.sent(GetFullChannelRequest)) == 1  # fetched once, then cached in the runner
    assert saved == [(CHANNEL.chat_id, {"type": "none"})]
    assert stats.reactions == 0 and not client.sent(SendReactionRequest)


async def test_rejected_reaction_disables_reactions_in_chat() -> None:
    errors = {SendReactionRequest: tg_errors.ReactionInvalidError(None)}
    r, client, saved, _ = reacting_setup(cached={"type": "all", "custom": False}, errors=errors)
    stats = await r.run(client, ACCOUNT, 120, ActivityOptions(reaction_chance=100))
    assert len(client.sent(SendReactionRequest)) == 1 and stats.reactions == 0
    assert saved == [(CHANNEL.chat_id, {"type": "none"})] and stats.read == 6  # reading goes on


async def test_reaction_limit_and_chance() -> None:
    r, client, _, limiter = reacting_setup(cached={"type": "all", "custom": False}, limit=1)
    stats = await r.run(client, ACCOUNT, 120, ActivityOptions(reaction_chance=100))
    assert stats.reactions == 1 and limiter.used == 1
    r, client, _, _ = reacting_setup(cached={"type": "all", "custom": False})
    stats = await r.run(client, ACCOUNT, 120, ActivityOptions(reaction_chance=0))
    assert stats.reactions == 0 and not client.sent(SendReactionRequest)


def test_activity_options_from_campaign() -> None:
    assert activity_options(None) is None
    assert activity_options(Campaign(idle_activity=False)) is None
    targets = [CampaignTarget(chat_id=7), CampaignTarget(chat_id=8)]
    campaign = Campaign(idle_activity=True, activity_scope=ActivityScope.SELECTED, activity_chat_ids=[3, 4],
                        activity_reaction_chance=25, targets=targets)  # fmt: skip
    options = activity_options(campaign)
    assert options == ActivityOptions(scope=ActivityScope.SELECTED, chat_ids=frozenset({3, 4}),
                                      exclude_chat_ids=frozenset({7, 8}), reaction_chance=25)  # fmt: skip


def bad_request():
    return tg_errors.BadRequestError(None, "SOMETHING_UNKNOWN")


async def visit_three(history, errors=None):
    clock = Clock()
    switch, events = FakeSwitch(), []
    client = FakeClient(clock, history, [], errors=errors)
    r = runner([CHANNEL, SUPERGROUP, GROUP], clock, switch=switch, events=events)
    stats = await r.run(client, ACCOUNT, 120, ActivityOptions())
    return stats, switch, events, client


async def test_unexplained_bad_requests_mean_spam_block() -> None:
    history = {CHANNEL.tg_chat_id: bad_request(), SUPERGROUP.tg_chat_id: bad_request(), GROUP.tg_chat_id: []}
    stats, switch, events, client = await visit_three(history)
    assert stats.stopped_by == "SPAM_SUSPECTED" and switch.turned_off == [(1, 24 * 3600)]
    assert len(client.sent(GetHistoryRequest)) == 2  # the third chat is not touched
    assert events[-1][1:] == (AccountEventType.ERROR, {"code": "SPAM_SUSPECTED", "during": "activity",
                                                       "error": str(bad_request())})  # fmt: skip


async def test_single_bad_request_or_known_chat_errors_do_not_stop() -> None:
    history = {CHANNEL.tg_chat_id: bad_request(), SUPERGROUP.tg_chat_id: [], GROUP.tg_chat_id: []}
    stats, switch, _, _ = await visit_three(history)
    assert stats.stopped_by is None and stats.chats == 2 and switch.turned_off == []
    private = tg_errors.ChannelPrivateError(None)
    history = {CHANNEL.tg_chat_id: private, SUPERGROUP.tg_chat_id: private, GROUP.tg_chat_id: []}
    stats, switch, _, _ = await visit_three(history)
    assert stats.stopped_by is None and stats.chats == 1 and switch.turned_off == []


async def test_user_restricted_stops_like_peer_flood() -> None:
    history = {CHANNEL.tg_chat_id: tg_errors.UserRestrictedError(None), SUPERGROUP.tg_chat_id: [], GROUP.tg_chat_id: []}
    stats, switch, events, client = await visit_three(history)
    assert stats.stopped_by == "UserRestrictedError" and switch.turned_off == [(1, 24 * 3600)]
    assert len(client.sent(GetHistoryRequest)) == 1


async def test_bad_request_on_reaction_stops_reactions_for_the_session() -> None:
    r, client, _, _ = reacting_setup(
        cached={"type": "all", "custom": False}, errors={SendReactionRequest: bad_request()}
    )
    stats = await r.run(client, ACCOUNT, 120, ActivityOptions(reaction_chance=100))
    assert len(client.sent(SendReactionRequest)) == 1 and stats.read == 6 and stats.stopped_by is None


async def test_spam_suspicion_in_activity_requests_spambot_check() -> None:
    history = {CHANNEL.tg_chat_id: bad_request(), SUPERGROUP.tg_chat_id: bad_request(), GROUP.tg_chat_id: []}
    clock = Clock()
    reported = []

    async def reporter(account_id, trigger, delay):
        reported.append((account_id, trigger, delay))

    r = runner([CHANNEL, SUPERGROUP, GROUP], clock, switch=FakeSwitch(), events=[])
    r._report_spam = reporter
    await r.run(FakeClient(clock, history, []), ACCOUNT, 120, ActivityOptions())
    assert reported == [(1, "activity", 0)]


async def test_long_flood_wait_in_activity_requests_check_after_it() -> None:
    reported = []

    async def reporter(account_id, trigger, delay):
        reported.append((account_id, trigger, delay))

    for seconds in (30, 600):
        clock = Clock()
        flood = tg_errors.FloodWaitError(None, capture=seconds)
        client = FakeClient(clock, {CHANNEL.tg_chat_id: []}, [], errors={GetHistoryRequest: flood})
        r = runner([CHANNEL], clock, switch=FakeSwitch(), events=[])
        r._report_spam = reporter
        await r.run(client, ACCOUNT, 60, ActivityOptions())
    assert reported == [(1, "activity_flood", 0)]  # right away (possible "mute"); 30 s is too short to bother


# --- browsing by persona (ADR-037) ---


def test_reaction_chance_follows_the_persona_topics() -> None:
    peer = peer_of(CHANNEL)
    on_topic, off_topic = msg(1, peer, "Футбол сьогодні ввечері"), msg(2, peer, "weather report")
    assert reaction_chance(on_topic, ActivityOptions(reaction_chance=15)) == 15  # no topics: the base chance
    with_topics = ActivityOptions(reaction_chance=15, topics=("футбол", "football"))
    assert reaction_chance(on_topic, with_topics) == 45
    assert reaction_chance(off_topic, with_topics) == 7.5  # rarer, never zero
    assert reaction_chance(on_topic, ActivityOptions(reaction_chance=30, topics=("футбол",))) == 60  # capped


async def test_own_chats_are_opened_first_and_others_still_visited() -> None:
    clock = Clock()
    history = {c.tg_chat_id: [msg(i, peer_of(c)) for i in range(1, 3)] for c in (CHANNEL, SUPERGROUP)}
    client = FakeClient(clock, history, [])
    options = ActivityOptions(preferred_chat_ids=frozenset({SUPERGROUP.chat_id}))
    stats = await runner([CHANNEL, SUPERGROUP], clock).run(client, ACCOUNT, 120, options)
    assert stats.chat_ids == [SUPERGROUP.chat_id, CHANNEL.chat_id]  # without the pick the channel would go first
    other = Clock()
    client = FakeClient(other, history, [])
    plain = await runner([CHANNEL, SUPERGROUP], other).run(client, ACCOUNT, 120, ActivityOptions())
    assert plain.chat_ids == [CHANNEL.chat_id, SUPERGROUP.chat_id]


async def test_no_own_chats_means_browsing_as_usual() -> None:
    """The AI found nothing that fits the interests: the account still scrolls every chat (ADR-037)."""
    clock = Clock()
    history = {CHANNEL.tg_chat_id: [msg(i, peer_of(CHANNEL)) for i in range(1, 3)]}
    options = ActivityOptions(preferred_chat_ids=frozenset(), topics=())
    stats = await runner([CHANNEL], clock).run(FakeClient(clock, history, []), ACCOUNT, 60, options)
    assert stats.chat_ids == [CHANNEL.chat_id]
