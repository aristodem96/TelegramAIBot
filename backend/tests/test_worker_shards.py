"""Several worker processes (ADR-068): every job of an account reaches the process that owns the account, process 0
runs the schedule and the jobs of no account, and the admin overview and the monitor see every process."""

# ruff: noqa: F811  (the fixtures of the admin tests are reused by name)

import contextlib
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import select

from app.api.queue import Queue
from app.core.config import get_settings
from app.models import Publication, TgAccount
from app.services import monitor
from app.workers import launcher, queues, tg_worker

from tests.test_admin_stats import arq_redis  # isort: skip  # noqa: F401
from tests.test_admin_users import get, world  # isort: skip  # noqa: F401
from tests.test_interrupted_sends import publication  # isort: skip

BACKEND = Path(__file__).parents[1]


@pytest.fixture
def two(monkeypatch):
    monkeypatch.setattr(get_settings(), "worker_shards", 2)


def test_one_process_is_arq_as_before() -> None:
    assert get_settings().worker_shards == 1
    assert queues.all_queues() == ["arq:queue"] and queues.routing(7) == {} and queues.owned_here(7)


def test_an_account_belongs_to_one_process(two) -> None:
    assert queues.all_queues() == ["arq:queue", "arq:queue:1"]
    assert [queues.queue_for(a) for a in (4, 7, None)] == ["arq:queue", "arq:queue:1", "arq:queue"]
    assert queues.routing(7) == {"_queue_name": "arq:queue:1"}
    assert queues.owned_here(4) and not queues.owned_here(7)  # this test runs as process 0


async def test_the_panel_queues_a_job_for_the_process_of_its_account(two) -> None:
    class Pool:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str | None]] = []

        async def enqueue_job(self, function, *args, **kw):
            self.calls.append((function, kw.get("_queue_name")))

    pool = Pool()
    await Queue(pool).enqueue("sync_chats", 7, account=7, job_id="a")  # type: ignore[arg-type]
    await Queue(pool).enqueue("catalog_check", [1], account=None, job_id="b")  # type: ignore[arg-type]
    assert pool.calls == [("sync_chats", "arq:queue:1"), ("catalog_check", "arq:queue")]
    with pytest.raises(TypeError):
        await Queue(pool).enqueue("sync_chats", 7, job_id="c")  # type: ignore[arg-type,call-arg]  # never forgotten


class Jobs:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, tuple, str | None]] = []

    async def enqueue_job(self, name, *args, **kw):
        self.jobs.append((name, args, kw.get("_queue_name")))
        return object()


async def test_the_schedule_sends_every_job_to_the_process_of_its_account(db, two, monkeypatch) -> None:
    pubs = [await db.get(Publication, await publication(db)) for _ in range(2)]

    @contextlib.asynccontextmanager
    async def factory():
        yield db

    monkeypatch.setattr(tg_worker, "SessionFactory", factory)
    redis = Jobs()
    await tg_worker.tick({"redis": redis})
    sent = {args[0]: queue for name, args, queue in redis.jobs if name == "publish"}
    assert sent == {p.id: queues.queue_for(p.account_id) for p in pubs}
    assert set(sent.values()) == {"arq:queue", "arq:queue:1"}  # the two accounts live in different processes
    for name, args, queue in redis.jobs:
        if name in ("sync_chats", "backup_session_create"):  # jobs whose argument is the account
            assert queue == queues.queue_for(args[0]), name


def test_a_process_listens_to_its_queue_and_only_process_0_runs_the_schedule() -> None:
    code = "from app.workers.tg_worker import WorkerSettings as W; print(W.queue_name, len(W.cron_jobs))"
    seen = {}
    for shard in (0, 1):
        env = {**os.environ, "WORKER_SHARDS": "2", "WORKER_SHARD": str(shard)}
        run = subprocess.run([sys.executable, "-c", code], env=env, cwd=BACKEND, capture_output=True, text=True)
        assert run.returncode == 0, run.stderr[-2000:]
        seen[shard] = run.stdout.split()
    assert seen[0][0] == "arq:queue" and int(seen[0][1]) > 0
    assert seen[1] == ["arq:queue:1", "0"]


# ---- the launcher ----


class Child:
    def __init__(self, command, env) -> None:
        self.command, self.shard = command, env["WORKER_SHARD"]
        self.code: int | None = None
        self.signals: list[int] = []

    def poll(self) -> int | None:
        return self.code

    def send_signal(self, signum: int) -> None:
        self.signals.append(signum)
        self.code = 0  # each finishes its jobs and stops

    def wait(self) -> int:
        return self.code or 0


def test_the_launcher_is_arq_itself_for_one_process() -> None:
    called: list[list[str]] = []
    launcher.run(1, execvp=lambda file, argv: called.append(argv))
    assert called == [launcher.COMMAND]


def test_the_launcher_starts_every_process_and_stops_them_together(monkeypatch) -> None:
    children: list[Child] = []

    def popen(command, env):
        children.append(Child(command, env))
        return children[-1]

    def crash(_seconds: float) -> None:
        children[1].code = 3  # process 1 fell over

    monkeypatch.setattr(launcher.signal, "signal", lambda *a: None)  # leave the test runner's own handlers alone
    code = launcher.run(2, popen=popen, sleep=crash)
    assert [c.shard for c in children] == ["0", "1"] and all(c.command == launcher.COMMAND for c in children)
    assert children[0].signals == [signal.SIGTERM] and code == 3  # the other one stops too: the container restarts


def test_a_stop_reaches_every_process_once(monkeypatch) -> None:
    """A second SIGTERM could reach a worker already closing its connections, after arq gave the signal back."""
    children: list[Child] = []
    handlers: dict[int, object] = {}

    def popen(command, env):
        children.append(Child(command, env))
        return children[-1]

    def docker_stops(_seconds: float) -> None:
        handlers[signal.SIGTERM](signal.SIGTERM, None)  # type: ignore[operator]

    monkeypatch.setattr(launcher.signal, "signal", lambda signum, handler: handlers.__setitem__(signum, handler))
    assert launcher.run(2, popen=popen, sleep=docker_stops) == 0
    assert [c.signals for c in children] == [[signal.SIGTERM], [signal.SIGTERM]]


# ---- the monitor and the admin overview see every process ----


class Health:
    def __init__(self, alive: set[str]) -> None:
        self.alive = alive

    async def exists(self, key):
        return int(key in self.alive)

    async def zcard(self, key):
        return {"arq:queue": 3, "arq:queue:1": 4}.get(key, 0)


async def test_the_monitor_names_the_silent_process(two, monkeypatch) -> None:
    both = await monitor.check_worker(Health({"arq:queue:health-check", "arq:queue:1:health-check"}))
    assert [r.ok for r in both] == [True, True]
    silent = await monitor.check_worker(Health({"arq:queue:health-check"}))
    assert not silent[1].ok and silent[1].detail == "worker process 2 of 2 has not reported for a while"
    monkeypatch.setattr(get_settings(), "monitor_queue_max", 5)
    assert (await monitor.check_queue(Health(set()))).detail == "7 tasks wait in the queue (limit 5)"  # both queues


async def test_the_admin_overview_sees_every_process(world, arq_redis, two, monkeypatch) -> None:
    import app.api.deps as deps

    w = world
    monkeypatch.setattr(deps, "_redis", lambda: arq_redis)
    acc = await w.db.scalar(select(TgAccount).where(TgAccount.user_id == w.anna.id).order_by(TgAccount.id))
    await arq_redis.enqueue_job("sync_chats", acc.id, _job_id="sync:a", **queues.routing(acc.id))
    await arq_redis.enqueue_job("tick", _job_id="cron:tick:1")
    await arq_redis.set("arq:queue:health-check", b"ok")  # process 0 answers, process 1 does not
    await arq_redis.set(f"tg:account_owner:{acc.id}", b"host:1:w1", px=60_000)

    stats = (await get(w, "/stats/system")).json()
    assert (stats["worker_processes"], stats["worker_processes_alive"], stats["worker_alive"]) == (2, 1, False)
    jobs = {j["function"]: j for j in (await get(w, "/stats/system/queue")).json()["jobs"]}
    expected = queues.shard_of(acc.id)
    assert jobs["tick"]["process"] == 0 and jobs["sync_chats"]["process"] == expected
    assert stats["queue_length"] == 2  # both queues
    clients = (await get(w, "/stats/system/clients")).json()["accounts"]
    assert clients[0]["process"] == expected and clients[0]["jobs"] == ["sync_chats"]
