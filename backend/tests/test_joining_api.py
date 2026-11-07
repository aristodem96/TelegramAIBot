from datetime import UTC, datetime, timedelta

import httpx
import pytest
from telethon import errors as tg_errors

from app.api.deps import get_preview_store, get_throttle
from app.api.queue import Queue, get_queue
from app.core import crypto
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import JoinItem, TgAccount, User
from app.models.enums import AccountStatus, JoinItemStatus
from app.services.auth import Throttle
from app.services.telegram import join_preview
from app.services.telegram.join_preview import PreviewStore, new_preview, run_preview
from app.services.telegram.joiner import LinkPreview, create_join_task

from tests.test_auth import FakeCounter  # isort: skip


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    async def set(self, key, value, ex=None):
        self.data[key] = value

    async def get(self, key):
        return self.data.get(key)


class FakePool:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, tuple, str | None]] = []

    async def enqueue_job(self, function, *args, _job_id=None):
        self.jobs.append((function, args, _job_id))


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db):
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()

    def acct(user, i, **kw) -> TgAccount:
        return TgAccount(user_id=user.id, tg_user_id=i, session_enc=crypto.encrypt("S"), **kw)

    a1 = acct(a, 1, first_name="Alice")
    a2 = acct(a, 2, username="bob")
    dead = acct(a, 3, status=AccountStatus.DEAD)
    b1 = acct(b, 4, first_name="Mallory")
    db.add_all([a1, a2, dead, b1])
    await db.commit()

    app = create_app()
    pool, redis, counter = FakePool(), FakeRedis(), FakeCounter()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_queue] = lambda: Queue(pool)
    app.dependency_overrides[get_preview_store] = lambda: PreviewStore(redis)
    app.dependency_overrides[get_throttle] = lambda: Throttle(counter)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type(
            "W",
            (),
            dict(c=client, a=a, b=b, a1=a1, a2=a2, dead=dead, b1=b1, pool=pool, redis=redis, counter=counter, db=db),
        )


# --- previews ---


async def test_preview_is_queued_and_bad_links_fail_at_once(world):
    w = world
    r = await w.c.post(
        "/api/v1/joining/previews",
        json={
            "account_id": w.a1.id,
            "links": ["t.me/news_channel", "not a link", "@news_channel", "t.me/addlist/abcd1234"],
        },
        headers=auth(w.a),
    )
    assert r.status_code == 201
    body = r.json()
    assert body["finished"] is False
    items = body["items"]
    assert [i["status"] for i in items] == ["pending", "failed", "pending"]  # the duplicate @news_channel is dropped
    assert items[1]["error_code"] == "INVALID_LINK" and items[1]["link"] is None
    assert [i["kind"] for i in (items[0], items[2])] == ["username", "chatlist"]
    assert w.pool.jobs == [("join_preview", (body["id"],), f"join_preview:{body['id']}")]


async def test_preview_without_valid_links_is_finished_and_not_queued(world):
    w = world
    r = await w.c.post("/api/v1/joining/previews", json={"account_id": w.a1.id, "links": ["???"]}, headers=auth(w.a))
    assert r.json()["finished"] is True and w.pool.jobs == []


async def test_preview_checks_the_account_and_rate(world):
    w = world
    url = "/api/v1/joining/previews"
    body = {"account_id": w.b1.id, "links": ["@news_channel"]}
    assert (await w.c.post(url, json=body, headers=auth(w.a))).status_code == 404  # someone else's account
    dead = await w.c.post(url, json={**body, "account_id": w.dead.id}, headers=auth(w.a))
    assert (dead.status_code, dead.json()["code"]) == (409, "ACCOUNT_NOT_ACTIVE")
    for _ in range(30):
        await w.c.post(url, json={**body, "account_id": w.a1.id}, headers=auth(w.a))
    limited = await w.c.post(url, json={**body, "account_id": w.a1.id}, headers=auth(w.a))
    assert limited.status_code == 429


async def test_preview_polling_is_private(world):
    w = world
    started = await w.c.post(
        "/api/v1/joining/previews", json={"account_id": w.a1.id, "links": ["@news_channel"]}, headers=auth(w.a)
    )
    pid = started.json()["id"]
    assert (await w.c.get(f"/api/v1/joining/previews/{pid}", headers=auth(w.a))).status_code == 200
    assert (await w.c.get(f"/api/v1/joining/previews/{pid}", headers=auth(w.b))).status_code == 404
    assert (await w.c.get("/api/v1/joining/previews/unknown", headers=auth(w.a))).status_code == 404


class _Entity:
    def __init__(self, **kw):
        self.__dict__.update(kw)


async def test_run_preview_collects_results_and_stops_on_flood_wait(world, monkeypatch):
    w = world
    state = new_preview(w.a.id, w.a1.id, ["@first_one", "@second_one", "t.me/addlist/folder123", "@fourth_one"])
    calls = []

    async def fake_preview(client, link):
        calls.append(str(link))
        if link.value == "first_one":
            return LinkPreview(link, title="First", members_count=10, request_needed=True)
        if link.value == "second_one":
            raise tg_errors.UsernameNotOccupiedError(None)
        raise tg_errors.FloodWaitError(request=None, capture=30)

    monkeypatch.setattr(join_preview, "preview_link", fake_preview)
    store = PreviewStore(w.redis)
    await run_preview(store, state, client=None)
    first, second, third, fourth = state.entries
    assert (first.status, first.title, first.request_needed, first.members_count) == ("ok", "First", True, 10)
    assert (second.status, second.error_code) == ("failed", "NOT_FOUND")
    assert (third.error_code, fourth.error_code) == ("FLOOD_WAIT", "FLOOD_WAIT")
    assert len(calls) == 3  # nothing was asked after the FloodWait
    saved = await store.get(state.id)
    assert saved is not None and saved.finished and saved.entries[0].title == "First"


# --- tasks ---


async def test_create_task_and_progress(world):
    w = world
    r = await w.c.post(
        "/api/v1/joining/tasks",
        json={
            "account_ids": [w.a1.id, w.a2.id],
            "links": ["@news_channel", "t.me/+invitehash1"],
            "interval_seconds": 60,
        },
        headers=auth(w.a),
    )
    assert r.status_code == 201, r.text
    task = r.json()
    assert (task["status"], task["total"], task["pending"], task["accounts_count"]) == ("active", 4, 4, 2)
    assert task["interval_seconds"] == 60 and task["chat_filter_count"] is None

    items = (await w.c.get(f"/api/v1/joining/tasks/{task['id']}/items", headers=auth(w.a))).json()
    assert items["total"] == 4
    assert [i["account_name"] for i in items["items"][:1]] == ["Alice"]

    # the worker's results show up in the counters and filters
    rows = (await w.db.execute(JoinItem.__table__.select())).all()
    first = await w.db.get(JoinItem, rows[0].id)
    first.status, first.title = JoinItemStatus.JOINED, "News"
    second = await w.db.get(JoinItem, rows[1].id)
    second.status, second.error_code, second.error_text = JoinItemStatus.FAILED, "INVITE_EXPIRED", "expired"
    await w.db.commit()
    got = (await w.c.get(f"/api/v1/joining/tasks/{task['id']}", headers=auth(w.a))).json()
    assert (got["joined"], got["failed"], got["pending"]) == (1, 1, 2)
    failed = (
        await w.c.get(f"/api/v1/joining/tasks/{task['id']}/items", params={"status": "failed"}, headers=auth(w.a))
    ).json()
    assert [(i["error_code"], i["error_text"]) for i in failed["items"]] == [("INVITE_EXPIRED", "expired")]


async def test_task_validation_and_limits(world):
    w = world
    url = "/api/v1/joining/tasks"
    bad = await w.c.post(url, json={"account_ids": [w.a1.id], "links": ["nope!"]}, headers=auth(w.a))
    assert (bad.status_code, bad.json()["code"]) == (400, "JOIN_TASK_ERROR")
    foreign = await w.c.post(url, json={"account_ids": [w.b1.id], "links": ["@news_channel"]}, headers=auth(w.a))
    assert (foreign.status_code, foreign.json()["code"]) == (400, "JOIN_TASK_ERROR")  # not listed: no ids are revealed
    big = await w.c.post(
        url,
        json={"account_ids": list(range(1, 201)), "links": [f"@channel_{i:03d}" for i in range(11)]},
        headers=auth(w.a),
    )
    assert (big.status_code, big.json()["code"]) == (422, "TOO_MANY_JOINS")
    empty = await w.c.post(url, json={"account_ids": [], "links": ["@news_channel"]}, headers=auth(w.a))
    assert empty.status_code == 422


async def test_tasks_are_private_and_cancel_skips_pending(world):
    w = world
    task = await create_join_task(
        w.db,
        w.a.id,
        [w.a1.id],
        ["@news_channel", "@other_channel"],
        interval_seconds=60,
        now=datetime.now(UTC) - timedelta(minutes=5),
    )
    await w.db.commit()
    url = f"/api/v1/joining/tasks/{task.id}"
    assert (await w.c.get(url, headers=auth(w.b))).status_code == 404
    assert (await w.c.get(f"{url}/items", headers=auth(w.b))).status_code == 404
    assert (await w.c.post(f"{url}/cancel", headers=auth(w.b))).status_code == 404
    assert (await w.c.get(url, headers=auth(w.a))).json()["pending"] == 2

    cancelled = (await w.c.post(f"{url}/cancel", headers=auth(w.a))).json()
    assert (cancelled["status"], cancelled["skipped"], cancelled["pending"]) == ("cancelled", 2, 0)
    again = await w.c.post(f"{url}/cancel", headers=auth(w.a))
    assert again.status_code == 200 and again.json()["skipped"] == 2

    listing = (await w.c.get("/api/v1/joining/tasks", headers=auth(w.a))).json()
    assert [t["id"] for t in listing["items"]] == [task.id] and listing["total"] == 1
    assert (await w.c.get("/api/v1/joining/tasks", headers=auth(w.b))).json()["total"] == 0
    only_active = await w.c.get("/api/v1/joining/tasks", params={"status": "active"}, headers=auth(w.a))
    assert only_active.json()["total"] == 0


async def test_folder_chats_joined_are_listed(world):
    w = world
    task = await create_join_task(w.db, w.a.id, [w.a1.id], ["t.me/addlist/folder123"], chat_filter=[-1001, -1002])
    item = task.items[0]
    item.status, item.joined_count = JoinItemStatus.JOINED, 2
    item.details = {"chats": [{"tg_chat_id": -1001, "title": "One"}, {"tg_chat_id": -1002, "title": "Two"}]}
    await w.db.commit()
    got = (await w.c.get(f"/api/v1/joining/tasks/{task.id}/items", headers=auth(w.a))).json()["items"][0]
    assert got["chats"] == ["One", "Two"] and got["joined_count"] == 2
    assert (await w.c.get(f"/api/v1/joining/tasks/{task.id}", headers=auth(w.a))).json()["chat_filter_count"] == 2
