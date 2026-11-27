"""Chat activity check (ADR-039) and the list with one row per chat."""

import asyncio
import random
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.functions.messages import GetFullChatRequest, GetHistoryRequest

from app.api.deps import get_redis
from app.models import AccountChat, Chat
from app.models.enums import ChatType
from app.services.telegram import chat_activity

from tests.test_chats_api import auth, world  # isort: skip  # noqa: F401

# ruff: noqa: F811

NOW = datetime.now(UTC).replace(microsecond=0)  # the job measures against the real clock


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.locks: dict[str, asyncio.Lock] = {}

    async def set(self, key, value, ex=None):
        self.data[key] = value

    async def get(self, key):
        return self.data.get(key)

    def lock(self, name, timeout=None, blocking_timeout=None):
        return self.locks.setdefault(name, asyncio.Lock())


def msg(id_, minutes_ago):
    return SimpleNamespace(id=id_, date=NOW - timedelta(minutes=minutes_ago))


class FakeTg:
    """History of one chat (newest first) and its members."""

    def __init__(self, history, members=500, fail=None):
        self.history = history
        self.members = members
        self.fail = fail
        self.calls = 0

    async def __call__(self, request):
        self.calls += 1
        if self.fail is not None:
            raise self.fail
        if isinstance(request, GetFullChannelRequest):
            return SimpleNamespace(full_chat=SimpleNamespace(participants_count=self.members))
        if isinstance(request, GetFullChatRequest):
            participants = SimpleNamespace(participants=[object()] * self.members)
            return SimpleNamespace(full_chat=SimpleNamespace(participants=participants))
        assert isinstance(request, GetHistoryRequest)
        found = [m for m in self.history if request.offset_date is None or m.date < request.offset_date]
        if request.offset_id:
            found = [m for m in found if m.id < request.offset_id]
        return SimpleNamespace(messages=found[: request.limit])


def supergroup():
    return Chat(id=1, tg_chat_id=-1001234567890, type=ChatType.SUPERGROUP, title="g"), AccountChat(access_hash=7)


async def test_supergroup_messages_are_counted_by_ids() -> None:
    chat, link = supergroup()
    # newest #1000 a minute ago; the last one before "24 h ago" is #880 -> 120 messages in a day
    tg = FakeTg([msg(1000, 1), msg(950, 600), msg(880, 25 * 60), msg(10, 48 * 60)], members=500)
    assert await chat_activity.measure(tg, chat, link, NOW) == (500, 120)
    quiet = FakeTg([msg(42, 30 * 60)], members=12)  # nothing in the last day
    assert await chat_activity.measure(quiet, chat, link, NOW) == (12, 0)


async def test_basic_group_messages_are_listed() -> None:
    chat = Chat(id=2, tg_chat_id=-555, type=ChatType.GROUP, title="old")
    tg = FakeTg([msg(i, 300 - i) for i in range(300, 100, -1)] + [msg(5, 26 * 60)], members=3)
    members, messages = await chat_activity.measure(tg, chat, AccountChat(), NOW)
    assert members == 3 and messages == 200


async def test_check_picks_working_accounts_and_records_the_numbers(world) -> None:
    w = world
    state = await chat_activity.plan_check(w.db, w.a.id, [w.g1.id, w.g2.id, 999])
    # g1 has the dead account a2 too: only alive a1 measures; 999 is not a chat of the user
    assert sorted(state.pairs) == sorted([(w.a1.id, w.g1.id), (w.a1.id, w.g2.id)]) and state.missing == [999]
    store = chat_activity.CheckStore(FakeRedis())
    await store.save(state)
    for link in await w.db.scalars(select(AccountChat).where(AccountChat.account_id == w.a1.id)):
        link.access_hash = 7
    w.g1.tg_chat_id, w.g2.tg_chat_id = -1001000000001, -1001000000002  # real supergroup ids
    await w.db.commit()

    async def no_sleep(seconds):
        pass

    tg = FakeTg([msg(1000, 1), msg(990, 25 * 60)], members=77)
    await chat_activity.run_account(w.db, store, state.id, tg, w.a1.id, [w.g1.id, w.g2.id], sleep=no_sleep,
                                    rng=random.Random(1))  # fmt: skip
    await w.db.refresh(w.g1)
    assert (w.g1.members_count, w.g1.messages_24h) == (77, 10) and w.g1.activity_checked_at is not None
    progress = await store.get(state.id)
    assert (progress.done, progress.failed, progress.finished) == (2, 0, True)

    flood = await chat_activity.plan_check(w.db, w.a.id, [w.g1.id, w.g2.id])
    await store.save(flood)
    await chat_activity.run_account(w.db, store, flood.id, FakeTg([], fail=tg_errors.FloodWaitError(None, capture=30)),
                                    w.a1.id, [w.g1.id, w.g2.id], sleep=no_sleep)  # fmt: skip
    progress = await store.get(flood.id)
    assert (progress.failed, progress.errors, progress.finished) == (2, {"FLOOD_WAIT": 2}, True)


async def test_list_per_chat_with_its_accounts_and_activity_filter(world) -> None:
    w = world
    w.g1.messages_24h, w.g1.members_count, w.g1.activity_checked_at = 40, 300, NOW
    w.g2.messages_24h, w.g2.members_count, w.g2.activity_checked_at = 3, 300, NOW
    w.ch.messages_24h, w.ch.members_count, w.ch.activity_checked_at = 0, 1000, NOW
    await w.db.commit()
    url = "/api/v1/chats/grouped"
    body = (await w.c.get(url, headers=auth(w.a))).json()
    assert [i["title"] for i in body["items"]] == ["Crypto Chat", "News", "Silent"] and body["total"] == 3
    crypto = body["items"][0]
    assert sorted(a["account_id"] for a in crypto["accounts"]) == sorted([w.a1.id, w.a2.id])  # one row, two accounts
    assert crypto["messages_24h"] == 40 and crypto["accounts"][0]["folders"][0]["title"] == "Work"

    async def pick(**params):
        return [i["title"] for i in (await w.c.get(url, params=params, headers=auth(w.a))).json()["items"]]

    assert await pick(activity="alive") == ["Crypto Chat"]
    assert await pick(activity="quiet") == ["Silent"]
    assert await pick(activity="dead") == ["News"]
    assert await pick(activity="alive", alive_from=50) == []  # 40 a day is quiet with a higher bar
    assert await pick(activity="dead", min_members=500) == ["Crypto Chat", "News", "Silent"]
    assert await pick(state="excluded") == ["Silent"]
    assert (await w.c.get(url, headers=auth(w.b))).json()["total"] == 1  # only own accounts' chats


async def test_activity_check_api(world) -> None:
    w = world
    redis = FakeRedis()
    w.c._transport.app.dependency_overrides[get_redis] = lambda: redis
    r = await w.c.post("/api/v1/chats/activity-check", json={"chat_ids": [w.g1.id, w.ch.id]}, headers=auth(w.a))
    assert r.status_code == 201
    check = r.json()
    assert (check["total"], check["done"], check["finished"]) == (2, 0, False)
    assert w.pool.jobs[-1][:2] == ("chat_activity_check", (check["id"],))
    got = await w.c.get(f"/api/v1/chats/activity-check/{check['id']}", headers=auth(w.a))
    assert got.json()["id"] == check["id"]
    assert (await w.c.get(f"/api/v1/chats/activity-check/{check['id']}", headers=auth(w.b))).status_code == 404
