"""The search cache (saves requests, never decides) and the similar-channels step (ADR-042)."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl import types as tl
from telethon.tl.functions.channels import GetChannelRecommendationsRequest, GetFullChannelRequest
from telethon.tl.functions.contacts import SearchRequest
from telethon.tl.functions.messages import GetHistoryRequest

from app.models import AiUsage, DiscoveryCandidate, DiscoverySearch, TgAccount, User
from app.models.enums import AccountStatus, DiscoveryStatus
from app.services.ai.generator import Usage
from app.services.telegram import discovery as d
from app.services.telegram import discovery_cache as dc

NOW = datetime(2026, 11, 14, 12, 0, tzinfo=UTC)


async def no_sleep(_):
    return None


def fake_tools(expand, score, more=None):
    return d.AiTools(expand_queries=expand, score_relevance=score, more_queries=more or no_more)


async def no_more(topic, titles, used, **_):
    return [], Usage(1, 1), "m"  # the second wave is tested on its own; never the real AI


class FakeRedis:
    def __init__(self, *, broken=False):
        self.data: dict[str, str] = {}
        self.ttl: dict[str, int] = {}
        self.broken = broken

    async def get(self, key):
        if self.broken:
            raise ConnectionError("down")
        return self.data.get(key)

    async def set(self, key, value, ex=None):
        if self.broken:
            raise ConnectionError("down")
        self.data[key] = value
        self.ttl[key] = ex


def chan(cid, username, *, megagroup=True, members=500, **kw):
    values = dict(id=cid, title=f"T{cid}", photo=tl.ChatPhotoEmpty(), date=NOW, megagroup=megagroup,
                  broadcast=not megagroup, access_hash=cid * 7, username=username,
                  participants_count=members)  # fmt: skip
    return tl.Channel(**(values | kw))


def msg(i, hours_ago, uid):
    return tl.Message(id=i, peer_id=tl.PeerChannel(1), date=NOW - timedelta(hours=hours_ago), message="hello there",
                      from_id=tl.PeerUser(uid))  # fmt: skip


class FakeTg:
    def __init__(self, found=None, full=None, similar=None, flood_on=None, flood_similar=False):
        self.found, self.full, self.similar = found or {}, full or {}, similar or {}
        self.flood_on, self.flood_similar = flood_on, flood_similar
        self.requests = []

    def asked(self, kind):
        return [r for r in self.requests if isinstance(r, kind)]

    async def __call__(self, request):
        self.requests.append(request)
        if isinstance(request, SearchRequest):
            if request.q == self.flood_on:
                raise tg_errors.FloodWaitError(None, capture=30)
            return SimpleNamespace(chats=self.found.get(request.q, []))
        if isinstance(request, GetFullChannelRequest):
            linked, chats = self.full[request.channel.channel_id]
            return SimpleNamespace(full_chat=SimpleNamespace(linked_chat_id=linked), chats=chats)
        if isinstance(request, GetChannelRecommendationsRequest):
            if self.flood_similar:
                raise tg_errors.FloodWaitError(None, capture=50)
            return SimpleNamespace(chats=self.similar.get(request.channel.channel_id, []))
        if isinstance(request, GetHistoryRequest):
            return SimpleNamespace(messages=[msg(n, n * 0.1, 100 + n % 20) for n in range(100)], users=[])
        raise AssertionError(request)


# ---- the cache itself ----


async def test_answers_are_kept_per_account_and_the_second_run_asks_nothing() -> None:
    redis = FakeRedis()
    found = {"crypto chat": [chan(1, "alpha"), chan(2, "beta")], "btc chat": [chan(3, "gamma")]}
    first = FakeTg(found=found)
    out = await d.collect(first, ["crypto chat", "btc chat"], sleep=no_sleep, cache=dc.DiscoveryCache(redis, 1))
    assert len(first.asked(SearchRequest)) == 2 and sorted(g.username for g in out.groups.values()) == [
        "alpha",
        "beta",
        "gamma",
    ]

    second = FakeTg(found=found)
    again = await d.collect(second, ["crypto chat", "btc chat"], sleep=no_sleep, cache=dc.DiscoveryCache(redis, 1))
    assert second.requests == []  # everything from the cache
    assert sorted(g.username for g in again.groups.values()) == ["alpha", "beta", "gamma"]
    assert again.groups[-1000000000001].peer.access_hash == 7  # the hash of the account that got it

    other_account = FakeTg(found=found)
    await d.collect(other_account, ["crypto chat"], sleep=no_sleep, cache=dc.DiscoveryCache(redis, 2))
    assert len(other_account.asked(SearchRequest)) == 1  # an access hash is valid for its account only
    assert all(":a1:" in k or ":a2:" in k for k in redis.data)
    assert set(redis.ttl.values()) == {dc.QUERY_TTL}


async def test_cached_answers_cost_no_pause() -> None:
    redis = FakeRedis()
    pauses = []

    async def count(seconds):
        pauses.append(seconds)

    client = FakeTg(found={"q": [chan(1, "alpha")]})
    await d.collect(client, ["q"], sleep=count, cache=dc.DiscoveryCache(redis, 1))
    asked_pauses = len(pauses)
    await d.collect(FakeTg(), ["q"], sleep=count, cache=dc.DiscoveryCache(redis, 1))
    assert asked_pauses == 1 and len(pauses) == 1  # the cached run did not wait


async def test_a_retry_after_a_flood_wait_continues_where_it_stopped() -> None:
    redis = FakeRedis()
    found = {"one": [chan(1, "alpha")], "two": [chan(2, "beta")], "three": [chan(3, "gamma")]}
    first = FakeTg(found=found, flood_on="two")
    out = await d.collect(first, ["one", "two", "three"], sleep=no_sleep, cache=dc.DiscoveryCache(redis, 1))
    assert out.flood_seconds == 30
    second = FakeTg(found=found)
    done = await d.collect(second, ["one", "two", "three"], sleep=no_sleep, cache=dc.DiscoveryCache(redis, 1))
    assert [r.q for r in second.asked(SearchRequest)] == ["two", "three"]  # "one" was kept, the failed "two" was not
    assert len(done.groups) == 3


async def test_fresh_search_reads_nothing_and_refreshes_the_cache() -> None:
    redis = FakeRedis()
    await d.collect(FakeTg(found={"q": [chan(1, "old")]}), ["q"], sleep=no_sleep, cache=dc.DiscoveryCache(redis, 1))
    fresh = FakeTg(found={"q": [chan(1, "newname")]})
    out = await d.collect(fresh, ["q"], sleep=no_sleep, cache=dc.DiscoveryCache(redis, 1, refresh=True))
    assert len(fresh.asked(SearchRequest)) == 1 and [g.username for g in out.groups.values()] == ["newname"]
    cached = await d.collect(FakeTg(), ["q"], sleep=no_sleep, cache=dc.DiscoveryCache(redis, 1))
    assert [g.username for g in cached.groups.values()] == ["newname"]  # the new answer replaced the old one


async def test_a_broken_or_corrupt_cache_is_just_a_miss() -> None:
    client = FakeTg(found={"q": [chan(1, "alpha")]})
    out = await d.collect(client, ["q"], sleep=no_sleep, cache=dc.DiscoveryCache(FakeRedis(broken=True), 1))
    assert [g.username for g in out.groups.values()] == ["alpha"]  # Redis down: the search still works
    redis = FakeRedis()
    cache = dc.DiscoveryCache(redis, 1)
    await d.collect(FakeTg(found={"q": [chan(1, "alpha")]}), ["q"], sleep=no_sleep, cache=cache)
    (key,) = redis.data
    for junk in ("not json", json.dumps([{"unexpected": 1}]), json.dumps({"a": 1})):
        redis.data[key] = junk
        again = FakeTg(found={"q": [chan(1, "alpha")]})
        out = await d.collect(again, ["q"], sleep=no_sleep, cache=dc.DiscoveryCache(redis, 1))
        assert len(again.asked(SearchRequest)) == 1 and len(out.groups) == 1  # asked Telegram again, no crash


async def test_the_discussion_group_of_a_channel_is_cached_too() -> None:
    redis = FakeRedis()
    found = {"q": [chan(20, "news", megagroup=False, members=9000, has_link=True)]}
    full = {20: (30, [chan(30, "discuss")])}
    await d.collect(FakeTg(found=found, full=full), ["q"], sleep=no_sleep, cache=dc.DiscoveryCache(redis, 1))
    second = FakeTg()
    out = await d.collect(second, ["q"], sleep=no_sleep, cache=dc.DiscoveryCache(redis, 1))
    assert second.requests == []
    group = out.groups[-1000000000030]
    assert (group.channel_title, group.channel_username, group.channel_peer) == ("T20", "news", (20, 140))


# ---- the whole search with the cache and the similar channels ----


def tools(*, relevance=None, calls=None):
    relevance = relevance or {}
    calls = calls if calls is not None else []

    async def expand(topic, **_):
        calls.append(topic)
        return ["crypto chat"], "en", Usage(10, 5), "m"

    async def score(topic, groups, **_):
        return {g["id"]: relevance.get(g["username"], 60) for g in groups}, Usage(20, 5), "m"

    return fake_tools(expand, score)


_n = iter(range(1000))


async def make_search(db, **kw):
    user = User(email=f"c{next(_n)}@x.io")
    db.add(user)
    await db.flush()
    account = TgAccount(user_id=user.id, tg_user_id=1, session_enc="x", status=AccountStatus.ACTIVE)
    db.add(account)
    await db.flush()
    search = DiscoverySearch(user_id=user.id, account_id=account.id, topic="crypto", **kw)
    db.add(search)
    await db.commit()
    return search


async def test_the_ai_queries_of_a_topic_are_shared_and_histories_are_reused(db) -> None:
    redis, calls = FakeRedis(), []
    found = {"crypto chat": [chan(1, "alpha"), chan(2, "beta")]}
    first = await make_search(db)
    client = FakeTg(found=found)
    await d.run_search(db, client, first, tools=tools(calls=calls), sleep=no_sleep, now=lambda: NOW,
                       cache=dc.DiscoveryCache(redis, first.account_id))  # fmt: skip
    assert calls == ["crypto"] and len(client.asked(GetHistoryRequest)) == 2

    second = await make_search(db)  # another user and account, the same topic
    client2 = FakeTg(found=found)
    await d.run_search(db, client2, second, tools=tools(calls=calls), sleep=no_sleep, now=lambda: NOW,
                       cache=dc.DiscoveryCache(redis, second.account_id))  # fmt: skip
    assert calls == ["crypto"]  # the queries came from the cache: no second AI request
    assert len(client2.asked(SearchRequest)) == 1  # but the results are per account
    again = await make_search(db)
    client3 = FakeTg(found=found)
    await d.run_search(db, client3, again, tools=tools(calls=calls), sleep=no_sleep, now=lambda: NOW,
                       cache=dc.DiscoveryCache(redis, first.account_id))  # fmt: skip
    assert client3.requests == []  # the same account again: nothing asked, histories included
    rows = list(await db.scalars(select(DiscoveryCandidate).where(DiscoveryCandidate.search_id == again.id)))
    assert sorted(r.username for r in rows) == ["alpha", "beta"] and all(
        r.measured and r.messages_24h > 100 for r in rows
    )
    usage = list(await db.scalars(select(AiUsage.user_id).where(AiUsage.user_id == again.user_id)))
    assert len(usage) == 2  # only the two ratings: no keyword request was made or recorded


async def test_a_fresh_search_does_not_trust_the_cache(db) -> None:
    redis, calls = FakeRedis(), []
    found = {"crypto chat": [chan(1, "alpha")]}
    s1 = await make_search(db)
    await d.run_search(db, FakeTg(found=found), s1, tools=tools(calls=calls), sleep=no_sleep, now=lambda: NOW,
                       cache=dc.DiscoveryCache(redis, s1.account_id))  # fmt: skip
    s2 = await make_search(db, use_cache=False)
    client = FakeTg(found=found)
    await d.run_search(db, client, s2, tools=tools(calls=calls), sleep=no_sleep, now=lambda: NOW,
                       cache=dc.DiscoveryCache(redis, s1.account_id, refresh=not s2.use_cache))  # fmt: skip
    assert calls == ["crypto", "crypto"] and client.asked(SearchRequest) and client.asked(GetHistoryRequest)


# ---- similar channels ----


def similar_world():
    """One chat and one channel with comments found by the query; Telegram knows two more channels like that one."""
    news = chan(20, "news", megagroup=False, members=9000, has_link=True)
    similar = [chan(21, "daily", megagroup=False, members=5000, has_link=True),
               chan(22, "nocomments", megagroup=False, members=8000)]  # fmt: skip
    return FakeTg(
        found={"crypto chat": [chan(1, "alpha"), news]},
        full={20: (30, [chan(30, "newsdiscuss")]), 21: (31, [chan(31, "dailydiscuss")])},
        similar={20: similar},
    )


async def test_few_groups_trigger_the_similar_channels_step(db) -> None:
    search = await make_search(db)
    client = similar_world()
    collected = await d.run_search(db, client, search, tools=tools(), sleep=no_sleep, now=lambda: NOW)
    assert len(client.asked(GetChannelRecommendationsRequest)) == 1  # one seed: the channel of "newsdiscuss"
    assert client.asked(GetChannelRecommendationsRequest)[0].channel.channel_id == 20
    rows = {r.username: r for r in await db.scalars(select(DiscoveryCandidate))}
    assert set(rows) == {"alpha", "newsdiscuss", "dailydiscuss"}  # the discussion group of the similar channel came in
    assert rows["dailydiscuss"].channel_title == "T21" and rows["dailydiscuss"].measured
    assert rows["alpha"].channel_title is None
    assert search.found_total == 3 and collected.flood_seconds is None and search.error_code is None


async def test_enough_groups_or_no_seed_means_no_similar_step(db, monkeypatch) -> None:
    monkeypatch.setattr(d, "RECOMMEND_BELOW", 2)  # three groups are enough
    search = await make_search(db)
    client = similar_world()
    await d.run_search(db, client, search, tools=tools(), sleep=no_sleep, now=lambda: NOW)
    assert client.asked(GetChannelRecommendationsRequest) == []
    monkeypatch.setattr(d, "RECOMMEND_BELOW", 40)
    lone = await make_search(db)
    plain = FakeTg(found={"crypto chat": [chan(1, "alpha")]})  # a chat, no channel: nothing to ask similar channels of
    await d.run_search(db, plain, lone, tools=tools(), sleep=no_sleep, now=lambda: NOW)
    assert plain.asked(GetChannelRecommendationsRequest) == []
    off_topic = await make_search(db)
    weak = similar_world()
    await d.run_search(db, weak, off_topic, tools=tools(relevance={"newsdiscuss": 40}), sleep=no_sleep, now=lambda: NOW)
    assert weak.asked(GetChannelRecommendationsRequest) == []  # a channel whose group fits the topic badly is no seed


async def test_a_flood_wait_on_similar_channels_keeps_the_result_and_skips_the_reading(db) -> None:
    search = await make_search(db)
    client = similar_world()
    client.flood_similar = True
    collected = await d.run_search(db, client, search, tools=tools(), sleep=no_sleep, now=lambda: NOW)
    assert collected.flood_seconds == 50
    assert search.status == DiscoveryStatus.DONE and search.error_code == "FLOOD_WAIT"
    rows = list(await db.scalars(select(DiscoveryCandidate)))
    assert {r.username for r in rows} == {"alpha", "newsdiscuss"} and not any(r.measured for r in rows)


async def test_similar_channels_are_cached(db) -> None:
    redis = FakeRedis()
    first = await make_search(db)
    await d.run_search(db, similar_world(), first, tools=tools(), sleep=no_sleep, now=lambda: NOW,
                       cache=dc.DiscoveryCache(redis, first.account_id))  # fmt: skip
    second = await make_search(db)
    client = similar_world()
    await d.run_search(db, client, second, tools=tools(), sleep=no_sleep, now=lambda: NOW,
                       cache=dc.DiscoveryCache(redis, first.account_id))  # fmt: skip
    assert client.requests == []  # the similar channels and their groups came from the cache too
    rows = await db.scalars(select(DiscoveryCandidate).where(DiscoveryCandidate.search_id == second.id))
    assert {r.username for r in rows} == {"alpha", "newsdiscuss", "dailydiscuss"}


def test_ttls_are_short_for_what_changes() -> None:
    assert dc.HISTORY_TTL <= 3 * 3600 and dc.QUERY_TTL <= 12 * 3600 and dc.KEYWORDS_TTL <= 14 * 86400


async def test_a_cut_off_rating_is_split_and_rated_again(db) -> None:
    from app.services.ai.generator import AiError

    batches = []

    async def score(topic, groups, **_):
        batches.append(len(groups))
        if len(groups) > 3:
            raise AiError("AI_TRUNCATED", "cut off")
        return {g["id"]: 70 for g in groups}, Usage(5, 5), "m"

    async def expand(topic, **_):
        return ["crypto chat"], "en", Usage(1, 1), "m"

    search = await make_search(db)
    found = {"crypto chat": [chan(i, f"group{i}") for i in range(1, 9)]}
    await d.run_search(db, FakeTg(found=found), search, tools=fake_tools(expand, score),
                       sleep=no_sleep, now=lambda: NOW)  # fmt: skip
    assert batches[:3] == [8, 4, 2]  # 8 -> 4 + 4 -> 2 + 2 ... until it fits
    rows = list(await db.scalars(select(DiscoveryCandidate).where(DiscoveryCandidate.search_id == search.id)))
    assert len(rows) == 8 and all(r.relevance == 70 for r in rows)  # every group got its score


async def test_a_single_group_that_cannot_be_rated_still_fails_the_search(db) -> None:
    from app.services.ai.generator import AiError

    async def score(topic, groups, **_):
        raise AiError("AI_TRUNCATED", "cut off")

    async def expand(topic, **_):
        return ["crypto chat"], "en", Usage(1, 1), "m"

    search = await make_search(db)
    with pytest.raises(d.SearchFailed) as err:
        await d.run_search(db, FakeTg(found={"crypto chat": [chan(1, "alpha")]}), search,
                           tools=fake_tools(expand, score), sleep=no_sleep)  # fmt: skip
    assert err.value.code == "AI_TRUNCATED"


# ---- the second wave of queries ----


def wave_tools(extra, calls):
    async def more(topic, titles, used, **_):
        calls.append((list(titles), list(used)))
        return extra, Usage(7, 3), "m"

    async def expand(topic, **_):
        return ["crypto chat"], "en", Usage(1, 1), "m"

    async def score(topic, groups, **_):
        return {g["id"]: 70 for g in groups}, Usage(5, 5), "m"

    return fake_tools(expand, score, more)


async def test_few_groups_start_a_second_wave_of_new_queries(db) -> None:
    search, calls = await make_search(db), []
    client = FakeTg(found={"crypto chat": [chan(1, "alpha")], "btc msk": [chan(2, "beta"), chan(3, "gamma")]})
    await d.run_search(db, client, search, tools=wave_tools(["btc msk", "crypto chat"], calls), sleep=no_sleep,
                       now=lambda: NOW)  # fmt: skip
    assert calls == [(["T1"], ["crypto chat"])]  # built from the title of the group that fits, knowing what was asked
    assert [r.q for r in client.asked(SearchRequest)] == ["crypto chat", "btc msk"]  # the repeated query is dropped
    assert search.queries == ["crypto chat", "btc msk"] and search.found_total == 3
    rows = {r.username for r in await db.scalars(select(DiscoveryCandidate))}
    assert rows == {"alpha", "beta", "gamma"} and all(r.measured for r in await db.scalars(select(DiscoveryCandidate)))
    kinds = list(await db.scalars(select(AiUsage.input_tokens).where(AiUsage.user_id == search.user_id)))
    assert 7 in kinds  # the second wave's tokens are recorded (as the service's own)


async def test_no_second_wave_when_the_plan_limit_is_already_met_or_nothing_fits(db) -> None:
    calls = []
    enough = await make_search(db, results_limit=2)
    found = {"crypto chat": [chan(1, "alpha"), chan(2, "beta"), chan(3, "gamma")]}
    await d.run_search(
        db, FakeTg(found=found), enough, tools=wave_tools(["new q"], calls), sleep=no_sleep, now=lambda: NOW
    )
    assert calls == []  # three rated groups already fill the two the plan shows
    weak = await make_search(db)

    async def meh(topic, groups, **_):
        return {g["id"]: 30 for g in groups}, Usage(1, 1), "m"  # fit, but below "a good example"

    tools = fake_tools(wave_tools([], calls).expand_queries, meh, wave_tools(["new q"], calls).more_queries)
    await d.run_search(db, FakeTg(found=found), weak, tools=tools, sleep=no_sleep, now=lambda: NOW)
    assert calls == []  # nothing fits well enough to build new queries from


async def test_a_second_wave_that_fails_or_floods_keeps_the_first_result(db) -> None:
    from app.services.ai.generator import AiError

    async def broken(topic, titles, used, **_):
        raise AiError("AI_UNAVAILABLE", "down")

    search = await make_search(db)
    base = wave_tools([], [])
    await d.run_search(db, FakeTg(found={"crypto chat": [chan(1, "alpha")]}), search,
                       tools=fake_tools(base.expand_queries, base.score_relevance, broken), sleep=no_sleep,
                       now=lambda: NOW)  # fmt: skip
    assert (
        search.status == DiscoveryStatus.DONE and search.error_code is None
    )  # the AI failing is not the user's problem

    flooded = await make_search(db)
    client = FakeTg(found={"crypto chat": [chan(1, "alpha")]}, flood_on="extra")
    collected = await d.run_search(
        db, client, flooded, tools=wave_tools(["extra"], []), sleep=no_sleep, now=lambda: NOW
    )
    assert collected.flood_seconds == 30 and flooded.status == DiscoveryStatus.DONE
    assert flooded.error_code == "FLOOD_WAIT"  # a partial result, and the user is told


async def test_the_second_wave_queries_are_cached_per_topic(db) -> None:
    redis, calls = FakeRedis(), []
    found = {"crypto chat": [chan(1, "alpha")], "btc msk": [chan(2, "beta")]}
    first = await make_search(db)
    await d.run_search(db, FakeTg(found=found), first, tools=wave_tools(["btc msk"], calls), sleep=no_sleep,
                       now=lambda: NOW, cache=dc.DiscoveryCache(redis, first.account_id))  # fmt: skip
    second = await make_search(db)
    client = FakeTg(found=found)
    await d.run_search(db, client, second, tools=wave_tools(["btc msk"], calls), sleep=no_sleep, now=lambda: NOW,
                       cache=dc.DiscoveryCache(redis, first.account_id))  # fmt: skip
    assert len(calls) == 1 and client.requests == []  # no second AI request and nothing asked of Telegram


# ---- the two modes ----


def mode_tools(modes, more_calls, relevance=None):
    relevance = relevance or {}

    async def expand(topic, **kw):
        modes.append(kw.get("mode"))
        return ["crypto chat"], "en", Usage(1, 1), "m"

    async def score(topic, groups, **_):
        return {g["id"]: relevance.get(g["username"], 60) for g in groups}, Usage(5, 5), "m"

    async def more(topic, titles, used, **_):
        more_calls.append(titles)
        return ["btc msk"], Usage(1, 1), "m"

    return fake_tools(expand, score, more)


async def test_precise_mode_is_quick_and_strict(db) -> None:
    modes, more_calls = [], []
    search = await make_search(db, mode="precise")
    client = similar_world()  # a chat, and a channel with comments that has similar channels
    await d.run_search(db, client, search, tools=mode_tools(modes, more_calls, {"newsdiscuss": 40, "alpha": 80}),
                       sleep=no_sleep, now=lambda: NOW)  # fmt: skip
    assert modes == ["precise"]  # the AI is asked for the close queries
    assert (
        more_calls == [] and client.asked(GetChannelRecommendationsRequest) == []
    )  # no second wave, no similar channels
    rows = {r.username: r.hidden_reason for r in await db.scalars(select(DiscoveryCandidate))}
    assert rows == {"alpha": None, "newsdiscuss": "off_topic"}  # 40 fits less than a precise search wants (50)


async def test_broad_mode_goes_wide_and_keeps_the_weaker_matches(db) -> None:
    modes, more_calls = [], []
    search = await make_search(db, mode="broad")
    client = similar_world()
    await d.run_search(db, client, search, tools=mode_tools(modes, more_calls, {"newsdiscuss": 40, "alpha": 80}),
                       sleep=no_sleep, now=lambda: NOW)  # fmt: skip
    assert modes == ["broad"] and len(more_calls) == 1  # the second wave was made from the good titles
    names = {r.username for r in await db.scalars(select(DiscoveryCandidate))}
    assert {"alpha", "newsdiscuss"} <= names  # 40 is enough for a broad search (25)


async def test_the_queries_of_the_two_modes_are_cached_apart(db) -> None:
    redis, modes = FakeRedis(), []
    for mode in ("precise", "broad", "precise"):
        search = await make_search(db, mode=mode)
        await d.run_search(db, FakeTg(found={"crypto chat": [chan(1, "alpha")]}), search,
                           tools=mode_tools(modes, []), sleep=no_sleep, now=lambda: NOW,
                           cache=dc.DiscoveryCache(redis, search.account_id))  # fmt: skip
    assert modes == ["precise", "broad"]  # a precise query set is not served to a broad search; the repeat is cached
