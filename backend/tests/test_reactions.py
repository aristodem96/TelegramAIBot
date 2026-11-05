import random
from datetime import UTC, datetime, timedelta

import pytest
from redis.asyncio import Redis
from telethon.tl import types as tl

from app.services.telegram.reactions import (
    ReactionLimiter,
    account_taste,
    can_react_to,
    choose_reaction,
    parse_available,
)

NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)
ALL = {"type": "all", "custom": False}


def message(reactions=None, out=False, age=timedelta(hours=1)):
    results = [tl.ReactionCount(reaction=r, count=c, chosen_order=o) for r, c, o in reactions or []]
    return tl.Message(id=1, peer_id=tl.PeerChannel(1), date=NOW - age, message="hi", out=out,
                      reactions=tl.MessageReactions(results=results) if reactions else None)  # fmt: skip


class Rng(random.Random):
    def __init__(self, value: float) -> None:
        super().__init__(0)
        self.value = value

    def random(self) -> float:
        return self.value


def test_parse_available() -> None:
    assert parse_available(tl.ChatReactionsNone()) == {"type": "none"}
    assert parse_available(tl.ChatReactionsAll(allow_custom=True)) == {"type": "all", "custom": True}
    assert parse_available(None) == ALL
    some = tl.ChatReactionsSome([tl.ReactionEmoji("👍"), tl.ReactionCustomEmoji(55), tl.ReactionEmoji("🔥")])
    assert parse_available(some) == {"type": "some", "emoji": ["👍", "🔥"], "custom": [55]}


def test_can_react_to() -> None:
    assert can_react_to(message(), NOW)
    assert not can_react_to(message(out=True), NOW)  # own message
    assert not can_react_to(message(age=timedelta(days=10)), NOW)  # too old
    assert not can_react_to(message([(tl.ReactionEmoji("👍"), 3, 0)]), NOW)  # already reacted
    assert can_react_to(message([(tl.ReactionEmoji("👍"), 3, None)]), NOW)


def test_taste_is_stable_per_account_and_differs_between_accounts() -> None:
    assert account_taste(1) == account_taste(1)
    assert account_taste(1) != account_taste(2)


def test_choose_respects_chat_settings() -> None:
    rng = random.Random(1)
    for _ in range(50):
        r = choose_reaction(rng, 1, False, ALL, message())
        assert isinstance(r, tl.ReactionEmoji)
    assert choose_reaction(rng, 1, False, {"type": "none"}, message()) is None
    some = {"type": "some", "emoji": ["🔥", "🥱"], "custom": []}
    assert {choose_reaction(rng, 1, False, some, message()).emoticon for _ in range(30)} == {"🔥"}
    exotic = {"type": "some", "emoji": ["🥱"], "custom": []}
    assert choose_reaction(rng, 1, False, exotic, message()).emoticon == "🥱"  # outside the everyday set
    assert choose_reaction(rng, 1, False, {"type": "some", "emoji": [], "custom": [55]}, message()) is None


def test_custom_emoji_only_for_premium() -> None:
    only_custom = {"type": "some", "emoji": [], "custom": [55]}
    assert choose_reaction(random.Random(1), 1, True, only_custom, message()) == tl.ReactionCustomEmoji(55)
    existing = message([(tl.ReactionCustomEmoji(77), 9, None)])
    allow_custom = {"type": "all", "custom": True}
    assert choose_reaction(Rng(0.0), 1, True, allow_custom, existing) == tl.ReactionCustomEmoji(77)  # joins it
    assert isinstance(choose_reaction(Rng(0.0), 1, False, allow_custom, existing), tl.ReactionEmoji)
    assert isinstance(choose_reaction(Rng(0.0), 1, True, ALL, existing), tl.ReactionEmoji)  # chat forbids custom


def test_joins_existing_reaction_sometimes() -> None:
    existing = message([(tl.ReactionEmoji("😢"), 5, None), (tl.ReactionPaid(), 100, None)])
    assert choose_reaction(Rng(0.1), 1, False, ALL, existing) == tl.ReactionEmoji("😢")
    assert choose_reaction(Rng(0.9), 1, False, ALL, existing).emoticon in account_taste(1)  # own taste instead


@pytest.fixture
async def redis():
    client = Redis.from_url("redis://localhost:6379/15")
    try:
        await client.ping()
    except Exception:
        pytest.skip("Redis is not running")
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


async def test_limiter_per_hour_and_day(redis: Redis) -> None:
    limiter = ReactionLimiter(redis, per_hour=2, per_day=3)
    for _ in range(2):
        assert await limiter.allow(1, NOW)
        await limiter.add(1, NOW)
    assert not await limiter.allow(1, NOW)  # hour limit
    assert await limiter.allow(2, NOW)  # other account
    next_hour = NOW + timedelta(hours=1)
    assert await limiter.allow(1, next_hour)
    await limiter.add(1, next_hour)
    assert not await limiter.allow(1, NOW + timedelta(hours=2))  # day limit
    assert await limiter.allow(1, NOW + timedelta(days=1))
