"""Auto-replies (ADR-038): templates API, the campaign's choice, who is answered and how, once per person."""

import json
import random
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl import types as tl
from telethon.tl.functions.messages import SetTypingRequest

from app.core import crypto
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import AiUsage, AutoReply, AutoReplyTemplate, Campaign, CampaignAccount, Post, StopWord, TgAccount, User
from app.models.enums import (
    AccountStatus,
    AutoReplyMode,
    AutoReplyStatus,
    CampaignStatus,
    StopWordKind,
)
from app.services.auto_reply import runner

NOW = datetime.now(UTC)


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db):
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()
    a1 = TgAccount(user_id=a.id, tg_user_id=111, session_enc=crypto.encrypt("S"), status=AccountStatus.ACTIVE,
                   first_name="Alice")  # fmt: skip
    a2 = TgAccount(user_id=a.id, tg_user_id=222, session_enc=crypto.encrypt("S"), status=AccountStatus.ACTIVE)
    post = Post(user_id=a.id, text="Hi! Details are in our channel")
    other_post = Post(user_id=b.id, text="not yours")
    db.add_all([a1, a2, post, other_post])
    await db.commit()

    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield SimpleNamespace(c=client, db=db, a=a, b=b, a1=a1, a2=a2, post=post, other_post=other_post)


# ---- templates and the campaign's choice ----


async def test_templates_are_checked_listed_and_used_by_a_campaign(world):
    w = world
    url = "/api/v1/auto-replies/templates"
    r = await w.c.post(url, json={"name": "Hello", "mode": "text"}, headers=auth(w.a))
    assert (r.status_code, r.json()["code"]) == (422, "POSTS_REQUIRED")
    r = await w.c.post(url, json={"name": "Hello", "post_ids": [w.other_post.id]}, headers=auth(w.a))
    assert (r.status_code, r.json()["code"]) == (404, "POST_NOT_FOUND")  # another user's post
    r = await w.c.post(url, json={"name": "AI", "mode": "ai"}, headers=auth(w.a))
    assert (r.status_code, r.json()["code"]) == (422, "INSTRUCTION_REQUIRED")
    r = await w.c.post(url, json={"name": "Hi", "post_ids": [w.post.id], "delay_min_seconds": 300,
                                  "delay_max_seconds": 100}, headers=auth(w.a))  # fmt: skip
    assert r.json()["code"] == "DELAY_RANGE"

    text = (await w.c.post(url, json={"name": "Hi", "post_ids": [w.post.id]}, headers=auth(w.a))).json()
    assert (text["mode"], text["post_ids"], text["delay_min_seconds"], text["skip_contacts"]) == (
        "text", [w.post.id], 60, True)  # fmt: skip
    ai = await w.c.post(url, json={"name": "Sales", "mode": "ai", "instruction": "Invite to @shop"}, headers=auth(w.a))
    assert ai.status_code == 201

    camp = await w.c.post("/api/v1/campaigns", json={"name": "C", "auto_reply_template_id": text["id"]},
                          headers=auth(w.a))  # fmt: skip
    assert camp.status_code == 201, camp.text
    assert camp.json()["auto_reply_template_id"] == text["id"]
    foreign = await w.c.post(url, json={"name": "B", "post_ids": [w.other_post.id]}, headers=auth(w.b))
    r = await w.c.patch(f"/api/v1/campaigns/{camp.json()['id']}", json={"auto_reply_template_id": foreign.json()["id"]},
                        headers=auth(w.a))  # fmt: skip
    assert (r.status_code, r.json()["code"]) == (404, "AUTO_REPLY_NOT_FOUND")

    listed = (await w.c.get(url, headers=auth(w.a))).json()
    assert [(t["name"], t["campaigns"]) for t in listed] == [("Sales", 0), ("Hi", 1)]
    assert (await w.c.get(url, headers=auth(w.b))).json()[0]["name"] == "B"  # own templates only

    patched = await w.c.patch(f"{url}/{text['id']}", json={"mode": "ai"}, headers=auth(w.a))
    assert patched.json()["code"] == "INSTRUCTION_REQUIRED"  # the whole template is checked
    assert (await w.c.delete(f"{url}/{text['id']}", headers=auth(w.b))).status_code == 404
    assert (await w.c.delete(f"{url}/{text['id']}", headers=auth(w.a))).status_code == 204
    campaign = await w.db.get(Campaign, camp.json()["id"])
    await w.db.refresh(campaign)
    assert campaign.auto_reply_template_id is None  # the campaign simply stops answering


# ---- who answers ----


async def test_assignments_follow_active_campaigns(world):
    w = world
    template = AutoReplyTemplate(user_id=w.a.id, name="t", mode=AutoReplyMode.TEXT, post_ids=[w.post.id],
                                 delay_min_seconds=60, delay_max_seconds=60, skip_contacts=True)  # fmt: skip
    w.db.add(template)
    await w.db.flush()
    active = Campaign(user_id=w.a.id, name="on", status=CampaignStatus.ACTIVE, auto_reply_template_id=template.id)
    paused = Campaign(user_id=w.a.id, name="off", status=CampaignStatus.PAUSED, auto_reply_template_id=template.id)
    plain = Campaign(user_id=w.a.id, name="none", status=CampaignStatus.ACTIVE)
    w.db.add_all([active, paused, plain])
    await w.db.flush()
    w.db.add_all([CampaignAccount(campaign_id=active.id, account_id=w.a1.id),
                  CampaignAccount(campaign_id=paused.id, account_id=w.a2.id),
                  CampaignAccount(campaign_id=plain.id, account_id=w.a2.id)])  # fmt: skip
    await w.db.commit()
    found = await runner.assignments(w.db)
    assert found == {w.a1.id: runner.Assignment(w.a1.id, template.id, active.id)}
    w.a1.status = AccountStatus.PAUSED
    await w.db.commit()
    assert await runner.assignments(w.db) == {}


# ---- one check ----


def person(uid, *, bot=False, contact=False, first="Ivan"):
    return tl.User(id=uid, access_hash=uid * 7, first_name=first, username=f"u{uid}", bot=bot, contact=contact)


def dialog(user, *, unread=1, out=False, minutes_ago=10, text="how much?"):
    message = SimpleNamespace(id=50, out=out, date=NOW - timedelta(minutes=minutes_ago), message=text)
    return SimpleNamespace(is_user=True, unread_count=unread, entity=user, message=message)


class FakeTg:
    def __init__(self, dialogs, history=None, fail: dict | None = None):
        self.dialogs = dialogs
        self.history = history or {}  # user id -> texts, newest first
        self.fail = fail or {}  # user id -> exception on send
        self.sent: list[tuple[int, str]] = []
        self.read: list[int] = []
        self.typing = 0

    async def get_dialogs(self, limit):
        return self.dialogs

    async def get_messages(self, user, limit):
        return [SimpleNamespace(out=False, message=t) for t in self.history.get(user.id, ["how much?"])]

    async def send_read_acknowledge(self, user, max_id):
        self.read.append(user.id)

    async def get_input_entity(self, user):
        return tl.InputPeerUser(user.id, user.access_hash)

    async def send_message(self, peer, text, **kwargs):
        if peer.user_id in self.fail:
            raise self.fail[peer.user_id]
        self.sent.append((peer.user_id, text))
        return SimpleNamespace(id=99)

    async def __call__(self, request):
        if isinstance(request, SetTypingRequest):
            self.typing += 1
            return True
        if type(request).__name__ == "SendMessageRequest":
            self.sent.append((request.peer.user_id, request.message))
            return SimpleNamespace(id=99)
        return True


async def no_sleep(seconds):
    pass


def ai_client(*texts):
    bodies = list(texts)

    async def create(**kwargs):
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps({"message": bodies.pop(0)}))],
            stop_reason="end_turn", model="claude-haiku-5-5",
            usage=SimpleNamespace(input_tokens=100, output_tokens=20, cache_read_input_tokens=0,
                                  cache_creation_input_tokens=0),
        )  # fmt: skip

    return SimpleNamespace(messages=SimpleNamespace(create=create))


async def text_template(w, **kw) -> AutoReplyTemplate:
    values = dict(user_id=w.a.id, name="t", mode=AutoReplyMode.TEXT, post_ids=[w.post.id], delay_min_seconds=60,
                  delay_max_seconds=120, skip_contacts=True) | kw  # fmt: skip
    template = AutoReplyTemplate(**values)
    w.db.add(template)
    await w.db.commit()
    return template


async def test_answers_due_people_once_and_skips_the_rest(world):
    w = world
    template = await text_template(w)
    ivan, bot, friend, own, early, handled = (person(501), person(502, bot=True), person(503, contact=True),
                                              person(222), person(505), person(506))  # fmt: skip
    tg = FakeTg([
        dialog(ivan), dialog(bot), dialog(friend), dialog(own), dialog(person(777000)),
        dialog(early, minutes_ago=0), dialog(handled, out=True), dialog(person(507), unread=0),
    ])  # fmt: skip
    result = await runner.scan(w.db, tg, w.a1, template, None, now=NOW, sleep=no_sleep, rng=random.Random(1))
    assert (result.sent, result.waiting) == (1, 1)  # Ivan; the early one waits for the delay
    assert tg.sent == [(501, "Hi! Details are in our channel")] and tg.read == [501] and tg.typing == 1
    row = await w.db.scalar(select(AutoReply))
    assert (row.peer_tg_id, row.peer_name, row.peer_username, row.incoming_text, row.status) == (
        501, "Ivan", "u501", "how much?", AutoReplyStatus.SENT)  # fmt: skip

    again = await runner.scan(w.db, tg, w.a1, template, None, now=NOW, sleep=no_sleep)
    assert again.sent == 0 and len(tg.sent) == 1  # once per person and account


async def test_ai_reply_counts_in_the_plan_and_respects_stop_words(world, monkeypatch):
    w = world
    template = await text_template(w, mode=AutoReplyMode.AI, post_ids=[], instruction="Invite to @shop")
    tg = FakeTg([dialog(person(601)), dialog(person(602))], history={601: ["price?", "hello"]})
    w.db.add(StopWord(kind=StopWordKind.WORD, pattern="casino"))
    await w.db.commit()
    result = await runner.scan(w.db, tg, w.a1, template, None, now=NOW, sleep=no_sleep,
                               ai_client=ai_client("Write to @shop, they will help", "Play casino now"))  # fmt: skip
    assert (result.sent, result.skipped) == (1, 1)
    assert tg.sent == [(601, "Write to @shop, they will help")]
    rows = {r.peer_tg_id: r for r in await w.db.scalars(select(AutoReply))}
    assert rows[601].incoming_text == "hello\nprice?"  # oldest first
    assert (rows[602].status, rows[602].error_code) == (AutoReplyStatus.SKIPPED, "STOP_WORD")
    kinds = [u.kind for u in await w.db.scalars(select(AiUsage))]
    assert kinds == ["auto_reply", "auto_reply"]


async def test_limits_errors_and_flood(world, monkeypatch):
    w = world
    template = await text_template(w)
    monkeypatch.setattr(runner.get_settings(), "auto_reply_max_per_hour", 1)
    blocked = person(702)
    tg = FakeTg([dialog(blocked), dialog(person(701))], fail={702: tg_errors.UserIsBlockedError(None)})
    result = await runner.scan(w.db, tg, w.a1, template, None, now=NOW, sleep=no_sleep)
    assert (result.failed, result.sent, result.stopped) == (1, 1, None)
    row = await w.db.scalar(select(AutoReply).where(AutoReply.peer_tg_id == 702))
    assert (row.status, row.error_code) == (AutoReplyStatus.FAILED, "USERISBLOCKED")
    later = await runner.scan(w.db, FakeTg([dialog(person(703))]), w.a1, template, None, now=NOW, sleep=no_sleep)
    assert later.stopped == "LIMIT" and later.sent == 0  # the hourly limit of the account

    monkeypatch.setattr(runner.get_settings(), "auto_reply_max_per_hour", 10)
    flood = FakeTg([dialog(person(704))], fail={704: tg_errors.FloodWaitError(None, capture=30)})
    with pytest.raises(tg_errors.FloodWaitError):
        await runner.scan(w.db, flood, w.a1, template, None, now=NOW, sleep=no_sleep)
    assert await w.db.scalar(select(AutoReply).where(AutoReply.peer_tg_id == 704)) is None  # tried again later


def test_reply_delay_is_stable_per_person() -> None:
    template = AutoReplyTemplate(delay_min_seconds=60, delay_max_seconds=240)
    first = runner.reply_delay(template, 1, 501)
    assert 60 <= first <= 240 and runner.reply_delay(template, 1, 501) == first


async def test_log_lists_own_answers_with_filters(world):
    w = world
    template = await text_template(w)
    w.db.add_all([
        AutoReply(user_id=w.a.id, account_id=w.a1.id, template_id=template.id, peer_tg_id=9_000_000_000_001,
                  peer_name="Ivan", peer_username="ivan", incoming_text="price?", reply_text="hi",
                  status=AutoReplyStatus.SENT),
        AutoReply(user_id=w.a.id, account_id=w.a2.id, peer_tg_id=2, peer_name="Olga", status=AutoReplyStatus.FAILED,
                  error_code="USERISBLOCKED"),
    ])  # fmt: skip
    await w.db.commit()
    url = "/api/v1/auto-replies/log"
    body = (await w.c.get(url, headers=auth(w.a))).json()
    assert body["total"] == 2
    ivan = next(i for i in body["items"] if i["peer_name"] == "Ivan")
    assert (ivan["account_name"], ivan["template_name"], ivan["peer_tg_id"]) == ("Alice", "t", "9000000000001")
    only = (await w.c.get(url, params={"status": "failed"}, headers=auth(w.a))).json()["items"]
    assert [i["peer_name"] for i in only] == ["Olga"]
    found = (await w.c.get(url, params={"q": "@ivan"}, headers=auth(w.a))).json()["items"]
    assert [i["peer_name"] for i in found] == ["Ivan"]
    assert (await w.c.get(url, headers=auth(w.b))).json()["total"] == 0


async def test_tick_queues_each_answering_account_with_a_pause(world):
    from arq.connections import ArqRedis

    from app.workers.tg_worker import _auto_reply_tick, auto_reply_key

    w = world
    redis = ArqRedis.from_url("redis://localhost:6379/14")
    try:
        await redis.ping()
    except Exception:
        pytest.skip("Redis is not running")
    await redis.flushdb()
    template = await text_template(w)
    campaign = Campaign(user_id=w.a.id, name="on", status=CampaignStatus.ACTIVE, auto_reply_template_id=template.id)
    w.db.add(campaign)
    await w.db.flush()
    w.db.add(CampaignAccount(campaign_id=campaign.id, account_id=w.a1.id))
    await w.db.commit()
    try:
        ctx = {"redis": redis}
        assert await _auto_reply_tick(ctx, w.db, NOW) == 1
        assert 0 < await redis.ttl(auto_reply_key(w.a1.id)) <= 180
        assert await _auto_reply_tick(ctx, w.db, NOW + timedelta(seconds=30)) == 0  # not due again yet
    finally:
        await redis.flushdb()
        await redis.aclose()


# ---- fixes 2026-11-11: a finished campaign still sending; people pushed down the dialog list ----


async def test_a_finished_campaign_answers_while_its_sends_go_on(world):
    """A one-time campaign is FINISHED right after planning; it answers until its last send is done."""
    from app.models import Chat, Publication
    from app.models.enums import ChatType, PublicationStatus

    w = world
    template = await text_template(w)
    once = Campaign(user_id=w.a.id, name="once", status=CampaignStatus.FINISHED, auto_reply_template_id=template.id)
    chat = Chat(tg_chat_id=-100, type=ChatType.SUPERGROUP, title="g")
    w.db.add_all([once, chat])
    await w.db.flush()
    w.db.add(CampaignAccount(campaign_id=once.id, account_id=w.a1.id))
    pub = Publication(user_id=w.a.id, campaign_id=once.id, account_id=w.a1.id, chat_id=chat.id, post_id=w.post.id,
                      status=PublicationStatus.PENDING, scheduled_at=NOW)  # fmt: skip
    w.db.add(pub)
    await w.db.commit()
    assert await runner.assignments(w.db) == {w.a1.id: runner.Assignment(w.a1.id, template.id, once.id)}
    pub.status = PublicationStatus.RETRY
    await w.db.commit()
    assert w.a1.id in await runner.assignments(w.db)
    pub.status = PublicationStatus.SENT  # the last send is done
    await w.db.commit()
    assert await runner.assignments(w.db) == {}
    pub.status, once.status = PublicationStatus.SKIPPED, CampaignStatus.PAUSED  # paused: its sends were skipped
    await w.db.commit()
    assert await runner.assignments(w.db) == {}


class DiffTg(FakeTg):
    """FakeTg whose latest dialogs are all groups; private messages come only through getDifference."""

    def __init__(self, people: dict[int, tuple[tl.User, int]], history=None):
        super().__init__([], history)
        self.people = people  # user id -> (user, minutes ago of their message)
        self.pts = 10
        self.delivered = False
        self.calls: list[str] = []

    async def __call__(self, request):
        from telethon.tl.functions.messages import GetPeerDialogsRequest
        from telethon.tl.functions.updates import GetDifferenceRequest, GetStateRequest
        from telethon.tl.types import updates as upd

        name = type(request).__name__
        self.calls.append(name)
        state = upd.State(pts=self.pts, qts=0, date=NOW, seq=1, unread_count=0)
        if isinstance(request, GetStateRequest):
            return state
        if isinstance(request, GetDifferenceRequest):
            assert request.pts == 10
            if self.delivered:
                return upd.DifferenceEmpty(date=NOW, seq=1)
            self.delivered = True
            messages = [
                tl.Message(id=40 + i, peer_id=tl.PeerUser(uid), date=NOW - timedelta(minutes=ago), message="hi")
                for i, (uid, (_, ago)) in enumerate(self.people.items())
            ]
            return upd.Difference(new_messages=messages, new_encrypted_messages=[], other_updates=[], chats=[],
                                  users=[u for u, _ in self.people.values()], state=state)  # fmt: skip
        if isinstance(request, GetPeerDialogsRequest):
            ids = [p.peer.user_id for p in request.peers]
            zero = dict(read_inbox_max_id=0, read_outbox_max_id=0, unread_mentions_count=0, unread_reactions_count=0,
                        unread_poll_votes_count=0, notify_settings=tl.PeerNotifySettings())  # fmt: skip
            dialogs = [tl.Dialog(peer=tl.PeerUser(uid), top_message=40 + i, unread_count=1, **zero)
                       for i, uid in enumerate(self.people) if uid in ids]  # fmt: skip
            messages = [
                tl.Message(id=40 + i, peer_id=tl.PeerUser(uid), date=NOW - timedelta(minutes=ago), message="hi")
                for i, (uid, (_, ago)) in enumerate(self.people.items())
            ]
            return SimpleNamespace(dialogs=dialogs, messages=messages, users=[u for u, _ in self.people.values()])
        return await super().__call__(request)


async def test_people_pushed_down_the_dialog_list_are_found_through_the_inbox(world):
    from redis.asyncio import Redis

    from app.services.auto_reply.inbox import Inbox

    w = world
    redis = Redis.from_url("redis://localhost:6379/14")
    try:
        await redis.ping()
    except Exception:
        pytest.skip("Redis is not running")
    await redis.flushdb()
    try:
        template = await text_template(w)
        inbox = Inbox(redis, w.a1.id)
        ivan, olga = person(801), person(802, first="Olga")
        tg = DiffTg({801: (ivan, 10), 802: (olga, 0)})  # Olga wrote just now: she waits for her delay

        first = await runner.scan(w.db, tg, w.a1, template, None, now=NOW, inbox=inbox, sleep=no_sleep)
        assert first.sent == 0 and tg.calls == ["GetStateRequest"]  # the first check only saves the state

        second = await runner.scan(w.db, tg, w.a1, template, None, now=NOW, inbox=inbox, sleep=no_sleep)
        assert (second.sent, second.waiting) == (1, 1) and tg.sent == [(801, "Hi! Details are in our channel")]
        assert set(await redis.hkeys(inbox.watch_key)) == {b"802"}  # Olga is watched, Ivan is answered

        later = NOW + timedelta(minutes=10)  # nothing new arrives, Olga's delay has passed
        third = await runner.scan(w.db, tg, w.a1, template, None, now=later, inbox=inbox, sleep=no_sleep)
        assert third.sent == 1 and tg.sent[-1][0] == 802
        assert await redis.hkeys(inbox.watch_key) == []
    finally:
        await redis.flushdb()
        await redis.aclose()
