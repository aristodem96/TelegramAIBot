"""Following background jobs from the panel: an action returns its job ids, `GET /jobs` tells how they go."""

from types import SimpleNamespace

import httpx
import pytest
from arq.jobs import JobStatus

from app.api.deps import get_redis
from app.api.queue import Queue, get_queue
from app.api.v1 import jobs as jobs_api
from app.core import crypto
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import TgAccount, User


class Redis:
    def __init__(self):
        self.data = {}
        self.jobs = []

    async def get(self, key):
        return self.data.get(key)

    async def set(self, key, value, ex=None):
        self.data[key] = value

    async def enqueue_job(self, function, *args, _job_id=None, _defer_by=None):
        self.jobs.append((function, args, _job_id))
        return SimpleNamespace(job_id=_job_id or "generated")


STATES = {}  # job id -> (arq status, result info)


class FakeJob:
    def __init__(self, job_id, redis, _queue_name=None):
        self.job_id = job_id

    async def status(self):
        return STATES.get(self.job_id, (JobStatus.not_found, None))[0]

    async def result_info(self):
        return STATES[self.job_id][1]


def finished(result, success=True):
    return SimpleNamespace(result=result, success=success)


@pytest.fixture
async def world(db, monkeypatch):
    STATES.clear()
    monkeypatch.setattr(jobs_api, "Job", FakeJob)
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()
    acc = TgAccount(user_id=a.id, tg_user_id=1, session_enc=crypto.encrypt("S"))
    db.add(acc)
    await db.commit()
    redis = Redis()
    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_redis] = lambda: redis
    app.dependency_overrides[get_queue] = lambda: Queue(redis)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield SimpleNamespace(c=client, a=a, b=b, acc=acc, redis=redis)


def auth(user):
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


async def test_an_action_hands_back_the_ids_of_its_jobs_and_remembers_whose_they_are(world):
    w = world
    r = await w.c.post("/api/v1/accounts/actions", json={"ids": [w.acc.id], "action": "spamcheck"}, headers=auth(w.a))
    assert r.status_code == 200, r.text
    (ref,) = r.json()["jobs"]
    assert ref["id"] == w.acc.id and ref["job_id"].startswith(f"spam_check:{w.acc.id}:manual")
    assert w.redis.data[f"jobtrack:{ref['job_id']}"] == str(w.a.id)
    privacy = await w.c.post(
        "/api/v1/accounts/privacy", json={"ids": [w.acc.id], "hide_phone": True}, headers=auth(w.a)
    )
    assert privacy.json()["jobs"][0]["job_id"].startswith(f"account_privacy:{w.acc.id}:")
    calls = await w.c.post(
        "/api/v1/accounts/privacy", json={"ids": [w.acc.id], "block_calls": True}, headers=auth(w.a)
    )  # a second change a moment later is its own job, not a duplicate of the first
    assert calls.json()["jobs"][0]["job_id"] not in ("", privacy.json()["jobs"][0]["job_id"])


async def test_the_state_of_a_job_is_told_in_words_the_panel_can_show(world):
    w = world
    for job_id in ("q", "d", "r", "ok", "bad", "boom", "old"):
        w.redis.data[f"jobtrack:{job_id}"] = str(w.a.id)
    STATES.update(
        {
            "q": (JobStatus.queued, None),
            "d": (JobStatus.deferred, None),
            "r": (JobStatus.in_progress, None),
            "ok": (JobStatus.complete, finished("cleared 4")),
            "bad": (JobStatus.complete, finished("failed AuthKeyUnregisteredError")),  # the job caught it and said so
            "boom": (JobStatus.complete, finished(None, success=False)),  # the job itself raised
        }
    )
    ids = "&".join(f"ids={i}" for i in ("q", "d", "r", "ok", "bad", "boom", "old"))
    got = {s["job_id"]: s for s in (await w.c.get(f"/api/v1/jobs?{ids}", headers=auth(w.a))).json()}
    assert [got[i]["state"] for i in ("q", "d", "r", "ok", "bad", "boom", "old")] == [
        "queued", "queued", "running", "done", "failed", "failed", "gone",
    ]  # fmt: skip
    assert got["ok"]["result"] == "cleared 4" and got["bad"]["result"] == "failed AuthKeyUnregisteredError"


async def test_someone_elses_job_or_an_unknown_one_tells_nothing(world):
    w = world
    w.redis.data["jobtrack:mine"] = str(w.a.id)
    STATES["mine"] = (JobStatus.complete, finished("done it"))
    STATES["theirs"] = (JobStatus.complete, finished("secret"))
    w.redis.data["jobtrack:theirs"] = str(w.b.id)
    got = {
        s["job_id"]: s
        for s in (await w.c.get("/api/v1/jobs?ids=mine&ids=theirs&ids=nothing", headers=auth(w.a))).json()
    }
    assert got["mine"]["state"] == "done"
    assert got["theirs"] == {"job_id": "theirs", "state": "gone", "result": None}  # no peeking at others' jobs
    assert got["nothing"]["state"] == "gone"
    assert (await w.c.get("/api/v1/jobs?ids=mine")).status_code == 401
