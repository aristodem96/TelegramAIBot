from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.api.deps import get_redis
from app.api.queue import Queue, get_queue
from app.core import crypto
from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import (
    AccountChat,
    Chat,
    DiscoveryCandidate,
    DiscoverySearch,
    GroupCollection,
    JoinTask,
    TgAccount,
    User,
)
from app.models.enums import AccountStatus, ChatType, CollectionStatus, DiscoveryStatus, JoinTaskStatus
from app.services import discovery as service
from app.services.billing.plans import ensure_default_plans
from app.services.billing.subscription import grant_plan


class FakePool:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, tuple, str | None]] = []

    async def enqueue_job(self, function, *args, _job_id=None, _defer_by=None):
        self.jobs.append((function, args, _job_id))


class FakeRedis:
    def __init__(self) -> None:
        self.cooldown: dict[str, int] = {}

    async def ttl(self, key):
        return self.cooldown.get(key, -2)  # Redis: -2 = no such key


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db):
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()

    def acct(user, i, **kw) -> TgAccount:
        return TgAccount(user_id=user.id, tg_user_id=i, session_enc=crypto.encrypt("S"), first_name=f"Acc{i}", **kw)

    a1, a2, a3, b1 = acct(a, 1), acct(a, 2), acct(a, 3, status=AccountStatus.DEAD), acct(b, 4)
    db.add_all([a1, a2, a3, b1])
    await db.commit()

    app = create_app()
    pool, redis = FakePool(), FakeRedis()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_queue] = lambda: Queue(pool)
    app.dependency_overrides[get_redis] = lambda: redis
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type("W", (), dict(c=client, a=a, b=b, a1=a1, a2=a2, a3=a3, b1=b1, pool=pool, redis=redis, db=db))


async def start(w, account, topic="crypto", user=None, **extra):
    return await w.c.post(
        "/api/v1/discovery/searches",
        json={"topic": topic, "account_id": account.id, **extra},
        headers=auth(user or w.a),
    )


async def finish_all(w):
    for s in await w.db.scalars(select(DiscoverySearch)):
        s.status = DiscoveryStatus.DONE
    await w.db.commit()


# ---- starting a search ----


async def test_start_queues_the_search(world):
    w = world
    r = await start(w, w.a1, "  крипто   чат ", min_members=100)
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["status"], body["topic"], body["min_members"], body["candidates"]) == (
        "queued",
        "крипто чат",
        100,
        None,
    )
    assert w.pool.jobs == [("discovery_search", (body["id"],), f"discovery:{body['id']}")]


async def test_search_mode_defaults_to_precise_and_can_be_broad(world):
    w = world
    default = (await start(w, w.a1)).json()
    await finish_all(w)
    broad = (await start(w, w.a1, "another", mode="broad")).json()
    assert (default["mode"], broad["mode"]) == ("precise", "broad")
    await finish_all(w)
    assert (await start(w, w.a1, "third", mode="wide")).status_code == 422


async def test_a_fresh_search_is_marked_not_to_use_the_cache(world):
    w = world
    normal = (await start(w, w.a1)).json()
    await finish_all(w)
    fresh = (await start(w, w.a1, "another", fresh=True)).json()
    flags = {s.id: s.use_cache for s in await w.db.scalars(select(DiscoverySearch))}
    assert flags == {normal["id"]: True, fresh["id"]: False}


async def test_start_refuses_foreign_dead_busy_and_cooling_accounts(world):
    w = world
    assert (await start(w, w.b1)).status_code == 404  # someone else's account
    dead = await start(w, w.a3)
    assert dead.status_code == 409 and dead.json()["code"] == "ACCOUNT_NOT_ACTIVE"
    assert (await start(w, w.a1)).status_code == 201
    busy = await start(w, w.a1, "another")
    assert busy.status_code == 409 and busy.json()["code"] == "SEARCH_RUNNING"  # one search at a time per account
    assert (await start(w, w.a2, "another")).status_code == 201  # another account is free
    w.redis.cooldown[service.FLOOD_KEY.format(account_id=w.a1.id)] = 90
    await finish_all(w)
    wait = await start(w, w.a1, "third")
    assert (
        wait.status_code == 409
        and wait.json()["code"] == "SEARCH_COOLDOWN"
        and wait.json()["params"] == {"seconds": 90}
    )
    assert (
        await w.c.post("/api/v1/discovery/searches", json={"topic": "x", "account_id": w.a1.id}, headers=auth(w.a))
    ).status_code == 422


async def test_plan_limits_searches_per_day_and_results(world, monkeypatch):
    w = world
    monkeypatch.setattr(get_settings(), "billing_enforce", True)
    await ensure_default_plans(w.db)
    await grant_plan(w.db, w.a.id, "start", 30)
    await w.db.commit()
    limits = (await w.c.get("/api/v1/discovery/limits", headers=auth(w.a))).json()
    assert limits["searches_per_day"] == 5 and limits["results_limit"] == 30 and limits["used"] == 0
    for i in range(5):
        assert (await start(w, w.a1, f"topic {i}")).status_code == 201
        await finish_all(w)
    refused = await start(w, w.a1, "one more")
    assert refused.status_code == 402 and refused.json()["code"] == "PLAN_LIMIT"
    assert refused.json()["params"]["kind"] == "searches_per_day" and refused.json()["params"]["limit"] == 5
    assert (
        await w.db.scalars(select(DiscoverySearch.results_limit))
    ).first() == 30  # the plan's cut is kept on the search
    await grant_plan(w.db, w.a.id, "business", 30)
    await w.db.commit()
    unlimited = (await w.c.get("/api/v1/discovery/limits", headers=auth(w.a))).json()
    assert unlimited["searches_per_day"] is None and unlimited["results_limit"] == 300
    assert (await start(w, w.a1, "business topic")).status_code == 201


async def test_cooldowns_are_listed_in_limits(world):
    w = world
    w.redis.cooldown[service.FLOOD_KEY.format(account_id=w.a2.id)] = 40
    limits = (await w.c.get("/api/v1/discovery/limits", headers=auth(w.a))).json()
    assert limits["cooldowns"] == {str(w.a2.id): 40}


# ---- the result ----


async def make_done_search(w, *, user=None, account=None):
    user, account = user or w.a, account or w.a1
    search = DiscoverySearch(user_id=user.id, account_id=account.id, topic="crypto", status=DiscoveryStatus.DONE,
                             stage="done", language="en", found_total=3)  # fmt: skip
    w.db.add(search)
    await w.db.flush()
    for i, (name, score) in enumerate([("lowgroup", 20), ("topgroup", 90), ("midgroup", 55)], start=1):
        comments = {"channel_title": "Crypto News", "channel_username": "cryptonews"} if name == "midgroup" else {}
        w.db.add(
            DiscoveryCandidate(
                search_id=search.id, tg_chat_id=-1001000000000 - i, username=name, title=name.title(),
                members_count=100 * i, score=score, relevance=score, measured=True, **comments,
            )
        )  # fmt: skip
    await w.db.commit()
    return search


async def test_result_is_sorted_and_shows_where_the_accounts_already_are(world):
    w = world
    search = await make_done_search(w)
    chat = Chat(tg_chat_id=-1001000000002, type=ChatType.SUPERGROUP, title="Top")
    w.db.add(chat)
    await w.db.flush()
    w.db.add(AccountChat(account_id=w.a1.id, chat_id=chat.id, is_member=True))
    await w.db.commit()
    body = (await w.c.get(f"/api/v1/discovery/searches/{search.id}", headers=auth(w.a))).json()
    assert [c["username"] for c in body["candidates"]] == ["topgroup", "midgroup", "lowgroup"]
    top = body["candidates"][0]
    assert (top["accounts_in"], top["accounts_total"]) == (1, 3)  # the user has 3 accounts, one is in it
    by_name = {c["username"]: c for c in body["candidates"]}
    assert by_name["midgroup"]["channel_title"] == "Crypto News"  # the comments group of a channel is marked
    assert by_name["topgroup"]["channel_title"] is None  # a plain chat
    assert (await w.c.get(f"/api/v1/discovery/searches/{search.id}", headers=auth(w.b))).status_code == 404
    listed = (await w.c.get("/api/v1/discovery/searches", headers=auth(w.a))).json()
    assert [s["id"] for s in listed] == [search.id] and listed[0]["candidates"] is None


# ---- collections ----


async def test_collection_joins_with_the_lead_account_and_skips_groups_it_is_in(world):
    w = world
    search = await make_done_search(w)
    cands = {c.username: c for c in await w.db.scalars(select(DiscoveryCandidate))}
    chat = Chat(tg_chat_id=cands["topgroup"].tg_chat_id, type=ChatType.SUPERGROUP, title="Top")
    w.db.add(chat)
    await w.db.flush()
    w.db.add(AccountChat(account_id=w.a1.id, chat_id=chat.id, is_member=True))
    await w.db.commit()

    chosen = [cands["topgroup"].id, cands["midgroup"].id]
    body = {"search_id": search.id, "candidate_ids": chosen, "account_ids": [w.a1.id, w.a2.id], "title": "Crypto"}
    r = await w.c.post("/api/v1/discovery/collections", json=body, headers=auth(w.a))
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["status"] == "joining" and out["lead_account_id"] == w.a1.id and out["title"] == "Crypto"
    assert [c["username"] for c in out["chats"]] == ["topgroup", "midgroup"]  # the order the user chose
    task = await w.db.get(JoinTask, out["join_task_id"])
    await w.db.refresh(task, ["items"])  # not a lazy load: the session may have dropped the object the request made
    assert task.links == [
        "@midgroup"
    ]  # the lead is in "top" already; only the lead joins, the others use the folder link
    assert {i.account_id for i in task.items} == {w.a1.id}
    assert out["join"] == {"total": 1, "done": 0, "failed": 0}


async def test_collection_with_nothing_to_join_goes_straight_to_the_folders(world):
    w = world
    search = await make_done_search(w)
    cand = await w.db.scalar(select(DiscoveryCandidate).where(DiscoveryCandidate.username == "topgroup"))
    chat = Chat(tg_chat_id=cand.tg_chat_id, type=ChatType.SUPERGROUP, title="Top")
    w.db.add(chat)
    await w.db.flush()
    w.db.add(AccountChat(account_id=w.a1.id, chat_id=chat.id, is_member=True))
    await w.db.commit()
    body = {"search_id": search.id, "candidate_ids": [cand.id], "account_ids": [w.a1.id]}
    out = (await w.c.post("/api/v1/discovery/collections", json=body, headers=auth(w.a))).json()
    assert out["join_task_id"] is None and out["status"] == "joining"
    due = await service.collections_due(w.db)
    assert [c.id for c in due] == [out["id"]]  # nothing to wait for: the next tick builds the folders


async def test_collection_validation(world):
    w = world
    search = await make_done_search(w)
    cand = await w.db.scalar(select(DiscoveryCandidate).limit(1))
    good = {"search_id": search.id, "candidate_ids": [cand.id], "account_ids": [w.a1.id]}
    post = lambda body, user=None: w.c.post("/api/v1/discovery/collections", json=body, headers=auth(user or w.a))  # noqa: E731
    assert (await post({**good, "candidate_ids": [999999]})).json()["code"] == "CANDIDATE_NOT_FOUND"
    assert (await post({**good, "account_ids": [w.b1.id]})).json()[
        "code"
    ] == "ACCOUNT_NOT_FOUND"  # not the user's account
    assert (await post({**good, "account_ids": [w.a3.id]})).json()["code"] == "ACCOUNT_NOT_ACTIVE"
    assert (await post(good, w.b)).status_code == 404  # someone else's search
    running = DiscoverySearch(user_id=w.a.id, account_id=w.a1.id, topic="x", status=DiscoveryStatus.RUNNING)
    w.db.add(running)
    await w.db.commit()
    assert (await post({**good, "search_id": running.id})).json()["code"] == "SEARCH_NOT_DONE"
    assert (await post({**good, "title": "this title is far too long"})).status_code == 422


async def test_collections_due_follows_the_join_tasks(world):
    w = world
    search = await make_done_search(w)
    tasks = [JoinTask(user_id=w.a.id, links=["@x"], interval_seconds=1, status=s)
             for s in (JoinTaskStatus.ACTIVE, JoinTaskStatus.DONE, JoinTaskStatus.DONE)]  # fmt: skip
    w.db.add_all(tasks)
    await w.db.flush()

    def coll(**kw):
        return GroupCollection(user_id=w.a.id, search_id=search.id, topic="t", lead_account_id=w.a1.id,
                               account_ids=[w.a1.id], chats=[], **kw)  # fmt: skip

    waiting = coll(join_task_id=tasks[0].id)
    ready = coll(join_task_id=tasks[1].id)
    sharing_done = coll(status=CollectionStatus.SHARING, share_task_id=tasks[2].id)
    sharing_waiting = coll(status=CollectionStatus.SHARING, share_task_id=tasks[0].id)
    done = coll(status=CollectionStatus.DONE, join_task_id=tasks[1].id)
    building = coll(status=CollectionStatus.BUILDING)
    w.db.add_all([waiting, ready, sharing_done, sharing_waiting, done, building])
    await w.db.commit()
    due = {c.id for c in await service.collections_due(w.db)}
    assert due == {ready.id, sharing_done.id}  # a step that just started is not run twice
    later = datetime.now(UTC) + timedelta(minutes=30)
    assert building.id in {c.id for c in await service.collections_due(w.db, later)}  # a step that died is run again


# ---- adding to an existing folder ----


async def folder_of(w, account, count=0, start=0, **kw):
    from app.models import AccountFolder

    chats = []
    for i in range(count):
        chat = Chat(tg_chat_id=-1007000000000 - start - i, type=ChatType.SUPERGROUP, title=f"In {i}")
        w.db.add(chat)
        chats.append(chat)
    await w.db.flush()
    folder = AccountFolder(account_id=account.id, tg_filter_id=7, title="Crypto", chat_ids=[c.id for c in chats], **kw)
    w.db.add(folder)
    await w.db.commit()
    return folder


async def test_groups_can_go_into_an_existing_folder_of_the_lead(world):
    w = world
    search = await make_done_search(w)
    cands = {c.username: c for c in await w.db.scalars(select(DiscoveryCandidate))}
    folder = await folder_of(w, w.a1, count=3)
    body = {"search_id": search.id, "candidate_ids": [cands["topgroup"].id, cands["midgroup"].id],
            "account_ids": [w.a1.id, w.a2.id], "folder_id": folder.id}  # fmt: skip
    r = await w.c.post("/api/v1/discovery/collections", json=body, headers=auth(w.a))
    assert r.status_code == 201, r.text
    assert r.json()["target_folder_id"] == folder.id and r.json()["status"] == "joining"
    limits = (await w.c.get("/api/v1/discovery/limits", headers=auth(w.a))).json()
    assert limits["folder_chats"] == 100 and limits["folder_chats_premium"] == 200


async def test_the_folder_must_be_the_leads_and_have_room(world):
    w = world
    search = await make_done_search(w)
    cands = {c.username: c for c in await w.db.scalars(select(DiscoveryCandidate))}
    ids = [cands["topgroup"].id, cands["midgroup"].id]
    theirs = await folder_of(w, w.a2)  # a folder of the second account, while the first one leads
    body = {"search_id": search.id, "candidate_ids": ids, "account_ids": [w.a1.id, w.a2.id], "folder_id": theirs.id}
    r = await w.c.post("/api/v1/discovery/collections", json=body, headers=auth(w.a))
    assert r.status_code == 404 and r.json()["code"] == "FOLDER_NOT_FOUND"
    w.a1.is_premium = False
    full = await folder_of(w, w.a1, count=100)
    body = {**body, "folder_id": full.id}
    r = await w.c.post("/api/v1/discovery/collections", json=body, headers=auth(w.a))
    assert r.status_code == 409 and r.json()["code"] == "FOLDER_FULL"
    from app.models import AccountFolder

    await w.db.delete(full)
    await w.db.commit()
    nearly = await folder_of(w, w.a1, count=99, start=1000)  # one place left, two groups chosen
    r = await w.c.post("/api/v1/discovery/collections", json={**body, "folder_id": nearly.id}, headers=auth(w.a))
    assert r.status_code == 409 and r.json()["code"] == "FOLDER_NOT_ENOUGH_SPACE" and r.json()["params"]["free"] == 1
    assert await w.db.scalar(select(AccountFolder.id).where(AccountFolder.id == nearly.id)) is not None
