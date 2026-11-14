from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl import types as tl
from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.functions.contacts import SearchRequest
from telethon.tl.functions.messages import GetHistoryRequest

from app.models import AiUsage, DiscoveryCandidate, DiscoverySearch, TgAccount, User
from app.models.enums import AccountStatus, DiscoveryStatus
from app.services.ai.generator import AiError, Usage
from app.services.telegram import discovery as d

NOW = datetime(2026, 11, 14, 12, 0, tzinfo=UTC)


async def no_sleep(_):
    return None


def fake_tools(expand, score, more=None):
    return d.AiTools(expand_queries=expand, score_relevance=score, more_queries=more or no_more)


async def no_more(topic, titles, used, **_):
    return [], Usage(1, 1), "m"  # the second wave is tested on its own; never the real AI


def chan(cid, username, *, megagroup=True, members=500, **kw):
    values = dict(id=cid, title=f"T{cid}", photo=tl.ChatPhotoEmpty(), date=NOW, megagroup=megagroup,
                  broadcast=not megagroup, access_hash=cid * 7, username=username,
                  participants_count=members)  # fmt: skip
    return tl.Channel(**(values | kw))


def msg(i, hours_ago, *, uid=None, text="hello there", bot=False):
    return tl.Message(id=i, peer_id=tl.PeerChannel(1), date=NOW - timedelta(hours=hours_ago), message=text,
                      from_id=tl.PeerUser(uid) if uid else None)  # fmt: skip


class FakeTg:
    def __init__(self, found=None, history=None, full=None, flood_on=None):
        self.found = found or {}  # query -> [channels]
        self.history = history or {}  # channel id -> (messages, users)
        self.full = full or {}  # channel id -> (linked chat id, [chats])
        self.flood_on = flood_on  # a query that raises FloodWait
        self.requests = []

    async def __call__(self, request):
        self.requests.append(request)
        if isinstance(request, SearchRequest):
            if request.q == self.flood_on:
                raise tg_errors.FloodWaitError(None, capture=30)
            return SimpleNamespace(chats=self.found.get(request.q, []))
        if isinstance(request, GetFullChannelRequest):
            linked, chats = self.full[request.channel.channel_id]
            return SimpleNamespace(full_chat=SimpleNamespace(linked_chat_id=linked), chats=chats)
        if isinstance(request, GetHistoryRequest):
            messages, users = self.history.get(request.peer.channel_id, ([], []))
            return SimpleNamespace(messages=messages, users=users)
        raise AssertionError(request)


# ---- pure parts ----


def test_as_candidate_keeps_only_public_writable_supergroups() -> None:
    assert d.as_candidate(chan(1, "ok")).username == "ok"
    assert d.as_candidate(chan(2, "ch", megagroup=False)) is None  # a channel
    assert d.as_candidate(chan(3, None)) is None  # private
    assert d.as_candidate(chan(4, "req", join_request=True)) is None  # needs approval
    assert d.as_candidate(chan(5, "ro", default_banned_rights=tl.ChatBannedRights(NOW, send_messages=True))) is None
    assert d.as_candidate(chan(6, "scam", scam=True)) is None
    assert d.as_candidate(chan(7, "small", members=10), min_members=100) is None
    assert d.as_candidate(chan(8, "unknown", members=None), min_members=100) is not None  # size not known: keep
    active_name = chan(9, None, usernames=[tl.Username("second", editable=False, active=True)])
    assert d.as_candidate(active_name).username == "second"


def test_analyze_exact_when_the_sample_reaches_back_a_day() -> None:
    messages = [msg(1, 1, uid=10), msg(2, 5, uid=11), msg(3, 30, uid=10), msg(4, 24 * 10, uid=12)]
    s = d.analyze(messages, {}, NOW)
    assert (s.sample_size, s.messages_24h, s.messages_7d, s.authors) == (4, 2, 3, 3)
    assert s.last_message_at == NOW - timedelta(hours=1)


def test_analyze_extrapolates_a_busy_group() -> None:
    messages = [msg(i, i * 0.03, uid=100 + i % 30) for i in range(100)]  # 100 messages in 3 hours
    s = d.analyze(messages, {}, NOW)
    assert s.messages_24h >= 700 and s.messages_7d >= s.messages_24h
    assert s.authors == 30


def test_analyze_bots_links_anonymous_and_service_messages() -> None:
    bot = SimpleNamespace(id=1, bot=True)
    person = SimpleNamespace(id=2, bot=False)
    messages = [
        msg(1, 1, uid=1, text="buy http://x.io"),
        msg(2, 2, uid=1, text="t.me/spam now"),
        msg(3, 3, uid=2, text="hi all"),
        msg(4, 4, text="anonymous admin post"),  # no person: not counted as an author
        tl.MessageService(id=5, peer_id=tl.PeerChannel(1), date=NOW, action=tl.MessageActionChatJoinedByLink(1)),
    ]
    s = d.analyze(messages, {1: bot, 2: person}, NOW)
    assert s.sample_size == 4 and s.authors == 2 and s.known_senders == 3
    assert s.bot_share == pytest.approx(0.67, abs=0.01) and s.link_share == 0.5
    assert d.analyze([], {}, NOW) == d.Signals()


def test_liveness_scale_and_penalties() -> None:
    busy = d.Signals(sample_size=100, messages_24h=200, last_message_at=NOW - timedelta(minutes=5), authors=40,
                     known_senders=100)  # fmt: skip
    quiet = d.Signals(sample_size=20, messages_24h=2, last_message_at=NOW - timedelta(hours=10), authors=5,
                      known_senders=20)  # fmt: skip
    old = d.Signals(
        sample_size=100, messages_24h=0, last_message_at=NOW - timedelta(days=9), authors=40, known_senders=100
    )
    assert d.liveness(busy, NOW) == 100
    assert 0 < d.liveness(quiet, NOW) < 40
    assert d.liveness(old, NOW) == 0 and d.liveness(d.Signals(), NOW) == 0
    one_voice = d.Signals(
        sample_size=100, messages_24h=200, last_message_at=busy.last_message_at, authors=1, known_senders=100
    )
    spam = d.Signals(sample_size=100, messages_24h=200, last_message_at=busy.last_message_at, authors=40,
                     known_senders=100, link_share=0.9)  # fmt: skip
    assert d.liveness(one_voice, NOW) < 40 and d.liveness(spam, NOW) < 50
    assert d.final_score(100, busy, NOW) == 100 and d.final_score(50, None, NOW) == 12  # not measured counts as silent


# ---- collecting ----


async def test_collect_finds_groups_and_the_discussion_group_of_a_channel() -> None:
    linked = chan(30, "discuss")
    client = FakeTg(
        found={
            "crypto chat": [
                chan(1, "a"),
                chan(2, "b", default_banned_rights=tl.ChatBannedRights(NOW, send_messages=True)),
            ],
            "crypto": [chan(20, "news", megagroup=False, members=9000, has_link=True), chan(1, "a")],
        },
        full={20: (30, [linked])},
    )
    out = await d.collect(client, ["crypto chat", "crypto"], sleep=no_sleep)
    assert sorted(g.username for g in out.groups.values()) == ["a", "discuss"]
    by_name = {g.username: g for g in out.groups.values()}
    assert (
        by_name["discuss"].channel_title == "T20" and by_name["discuss"].channel_username == "news"
    )  # comments of a channel
    assert by_name["a"].channel_title is None  # a plain chat
    assert out.flood_seconds is None
    assert any(isinstance(r, GetFullChannelRequest) for r in client.requests)


async def test_collect_keeps_what_it_found_on_flood_wait() -> None:
    client = FakeTg(found={"one": [chan(1, "a")]}, flood_on="two")
    out = await d.collect(client, ["one", "two", "three"], sleep=no_sleep)
    assert [g.username for g in out.groups.values()] == ["a"] and out.flood_seconds == 30
    assert sum(isinstance(r, SearchRequest) for r in client.requests) == 2  # "three" was never asked


# ---- the whole search ----


def tools(*, relevance=None, fail_queries=False):
    relevance = relevance or {}

    async def expand(topic, **_):
        if fail_queries:
            raise AiError("AI_UNAVAILABLE", "down")
        return ["crypto chat"], "en", Usage(10, 5), "m"

    async def score(topic, groups, **_):
        return {g["id"]: relevance.get(g["username"], 60) for g in groups}, Usage(20, 5), "m"

    return fake_tools(expand, score)


_n = iter(range(1000))


async def make_search(db, **kw):
    user = User(email=f"s{next(_n)}@x.io")
    db.add(user)
    await db.flush()
    account = TgAccount(user_id=user.id, tg_user_id=1, session_enc="x", status=AccountStatus.ACTIVE)
    db.add(account)
    await db.flush()
    search = DiscoverySearch(user_id=user.id, account_id=account.id, topic="crypto", **kw)
    db.add(search)
    await db.commit()
    return search


def lively(i):
    return ([msg(n, n * 0.1, uid=100 + n % 20) for n in range(100)], [])


async def test_search_ranks_by_topic_and_liveness_and_applies_the_plan_cut(db) -> None:
    search = await make_search(db, results_limit=2, min_members=0)
    client = FakeTg(
        found={"crypto chat": [chan(1, "hot"), chan(2, "dead"), chan(3, "offtopic"), chan(4, "meh")]},
        history={
            1: lively(1),
            2: ([msg(1, 24 * 20, uid=5)], []),  # nobody wrote for 20 days
            4: ([msg(1, 3, uid=5), msg(2, 30, uid=6)], []),
        },
    )
    await d.run_search(db, client, search, tools=tools(relevance={"offtopic": 5, "dead": 90, "hot": 80, "meh": 70}),
                       sleep=no_sleep, now=lambda: NOW)  # fmt: skip
    assert search.status == DiscoveryStatus.DONE and search.stage == "done" and search.language == "en"
    assert search.found_total == 4 and search.queries == ["crypto chat"]
    rows = list(await db.scalars(select(DiscoveryCandidate).order_by(DiscoveryCandidate.score.desc())))
    assert [r.username for r in rows] == ["hot", "meh"]  # cut to 2; "offtopic" was never measured, "dead" ranks last
    assert rows[0].measured and rows[0].messages_24h > 100 and rows[0].authors == 20
    assert not any(isinstance(r, GetHistoryRequest) and r.peer.channel_id == 3 for r in client.requests)
    usage = list(await db.scalars(select(AiUsage.kind)))
    assert usage and set(usage) == {"discovery"}  # service tokens, outside the user's AI limit


async def test_search_flood_wait_during_history_keeps_a_partial_result(db) -> None:
    search = await make_search(db)

    class Flooding(FakeTg):
        async def __call__(self, request):
            if isinstance(request, GetHistoryRequest) and request.peer.channel_id == 2:
                raise tg_errors.FloodWaitError(None, capture=40)
            return await super().__call__(request)

    client = Flooding(
        found={"crypto chat": [chan(1, "a", members=900), chan(2, "b", members=800)]}, history={1: lively(1)}
    )
    collected = await d.run_search(db, client, search, tools=tools(), sleep=no_sleep, now=lambda: NOW)
    assert collected.flood_seconds == 40
    assert search.status == DiscoveryStatus.DONE and search.error_code == "FLOOD_WAIT"
    rows = {r.username: r for r in await db.scalars(select(DiscoveryCandidate))}
    assert rows["a"].measured and not rows["b"].measured  # still listed, liveness unknown


async def test_search_with_nothing_found_and_with_ai_down(db) -> None:
    empty = await make_search(db)
    await d.run_search(db, FakeTg(), empty, tools=tools(), sleep=no_sleep, now=lambda: NOW)
    assert empty.status == DiscoveryStatus.DONE and empty.found_total == 0
    broken = await make_search(db)
    with pytest.raises(d.SearchFailed) as err:
        await d.run_search(db, FakeTg(), broken, tools=tools(fail_queries=True), sleep=no_sleep, now=lambda: NOW)
    assert err.value.code == "AI_UNAVAILABLE"
    flooded = await make_search(db)
    with pytest.raises(d.SearchFailed) as err:
        await d.run_search(db, FakeTg(flood_on="crypto chat"), flooded, tools=tools(), sleep=no_sleep, now=lambda: NOW)
    assert err.value.code == "FLOOD_WAIT"  # asked to wait before anything was found


async def test_search_dead_session_fails_it(db) -> None:
    search = await make_search(db)

    class Dead(FakeTg):
        async def __call__(self, request):
            if isinstance(request, GetHistoryRequest):
                raise tg_errors.AuthKeyUnregisteredError(None)
            return await super().__call__(request)

    with pytest.raises(d.SearchFailed) as err:
        await d.run_search(db, Dead(found={"crypto chat": [chan(1, "a")]}), search, tools=tools(), sleep=no_sleep,
                           now=lambda: NOW)  # fmt: skip
    assert err.value.code == "ACCOUNT_DEAD"
