"""How loaded the server is and when to expand it: the host, the disk forecast, the verdict, alerts and the API."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.api.deps import get_redis
from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import ServerSample, User
from app.models.enums import UserRole
from app.services import monitor
from app.services import server_stats as stats

GB = stats.GB
NOW = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)

MEMINFO = """MemTotal:        8000000 kB
MemFree:          500000 kB
MemAvailable:    2000000 kB
Buffers:          100000 kB
SwapTotal:       2000000 kB
SwapFree:        1500000 kB
"""


def test_the_host_files_are_read_into_bytes() -> None:
    mem = stats.parse_meminfo(MEMINFO)
    assert mem == {
        "total": 8_000_000 * 1024,
        "available": 2_000_000 * 1024,
        "swap_total": 2_000_000 * 1024,
        "swap_used": 500_000 * 1024,
    }
    assert stats.parse_loadavg("0.52 1.10 1.50 2/345 6789\n") == (0.52, 1.10, 1.50)
    assert (
        stats.parse_meminfo("MemTotal: 100 kB\nMemFree: 40 kB\n")["available"] == 40 * 1024
    )  # an old kernel: no MemAvailable


def snap(**kw) -> stats.Snapshot:
    base = dict(taken_at=NOW, disk_total=100 * GB, disk_used=40 * GB, mem_total=8 * GB, mem_available=6 * GB,
                swap_total=2 * GB, swap_used=0, load=(0.2, 0.3, 0.4), cpus=2)  # fmt: skip
    base.update(kw)
    return stats.Snapshot(**base)


def test_the_numbers_of_a_snapshot() -> None:
    s = snap(disk_used=85 * GB, mem_available=2 * GB, swap_used=1 * GB, load=(1, 2, 3))
    assert round(s.disk_percent) == 85 and round(s.mem_percent) == 75 and round(s.swap_percent) == 50
    assert s.load_per_cpu == 1.5  # the 15-minute load per core
    blind = snap(mem_total=None, mem_available=None, swap_total=None, load=None)  # not a Linux host
    assert blind.mem_percent is None and blind.swap_percent is None and blind.load_per_cpu is None


def line(days_ago: float, used_gb: float, points: int = 1):
    return NOW - timedelta(days=days_ago), int(used_gb * GB)


def test_the_forecast_says_when_the_disk_fills_up_at_the_current_growth() -> None:
    growing = [(NOW - timedelta(hours=h), int((50 - h * 0.05) * GB)) for h in range(0, 72, 3)][::-1]  # +1.2 GB a day
    f = stats.disk_forecast(growing, 100 * GB)
    assert f is not None and 1.1 * GB < f.bytes_per_day < 1.3 * GB
    assert f.days_left is not None and 38 < f.days_left < 44  # 50 GB free at 1.2 GB a day
    flat = [(NOW - timedelta(hours=h), 50 * GB) for h in range(0, 72, 3)][::-1]
    assert stats.disk_forecast(flat, 100 * GB).days_left is None  # not growing: no date
    shrinking = [(NOW - timedelta(hours=h), int((50 + h * 0.01) * GB)) for h in range(0, 72, 3)][::-1]  # a clean-up
    assert stats.disk_forecast(shrinking, 100 * GB).days_left is None
    assert stats.disk_forecast(growing[:5], 100 * GB) is None  # too few samples to say anything
    short = [(NOW - timedelta(minutes=m), int(50 * GB + m)) for m in range(0, 120, 5)][::-1]
    assert stats.disk_forecast(short, 100 * GB) is None  # two hours of history is not a trend


def test_the_verdict_names_what_says_it_is_time_to_expand(monkeypatch) -> None:
    s = get_settings()
    limits = {
        "monitor_disk_warn_percent": 80, "monitor_disk_max_percent": 90, "monitor_memory_warn_percent": 80,
        "monitor_memory_max_percent": 92, "monitor_load_warn": 1.0, "monitor_load_max": 2.0,
        "monitor_forecast_warn_days": 30, "monitor_forecast_max_days": 10,
    }  # fmt: skip
    for name, value in limits.items():
        monkeypatch.setattr(s, name, value)
    assert stats.assess(snap(), None) == []  # a healthy server says nothing
    levels = {r.metric: r.level for r in stats.assess(snap(disk_used=82 * GB), None)}
    assert levels == {"disk": "warn"}
    levels = {
        r.metric: r.level
        for r in stats.assess(snap(disk_used=95 * GB, mem_available=int(0.4 * GB), load=(3, 3, 5)), None)
    }
    assert levels == {"disk": "critical", "memory": "critical", "load": "critical"}
    # swap left full after a peak, while the memory is free (25% in use): not a reason (prod alert 2026-11-18)
    assert stats.assess(snap(swap_used=int(1.5 * GB)), None) == []
    levels = {r.metric: r.level for r in stats.assess(snap(swap_used=1 * GB, mem_available=int(1.4 * GB)), None)}
    assert levels == {"memory": "warn", "swap": "warn"}  # the memory is short and the swap is filling
    soon = stats.Forecast(1 * GB, 20)
    assert {r.metric: r.level for r in stats.assess(snap(), soon)} == {"forecast": "warn"}
    assert {r.metric: r.level for r in stats.assess(snap(), stats.Forecast(1 * GB, 4))} == {"forecast": "critical"}
    assert stats.assess(snap(), stats.Forecast(0.1 * GB, None)) == []  # not growing


# ---- samples ----


async def test_samples_are_recorded_trimmed_and_thinned_for_the_chart(db) -> None:
    await stats.record_sample(db, snap(taken_at=NOW - timedelta(days=60)))  # old
    await stats.record_sample(db, snap(taken_at=NOW))  # recording a new sample drops what is older than the retention
    rows = list(await db.scalars(select(ServerSample)))
    assert len(rows) == 1 and rows[0].taken_at == NOW
    for i in range(1, 700):
        db.add(ServerSample(taken_at=NOW - timedelta(minutes=5 * i), disk_total=100 * GB, disk_used=40 * GB))
    await db.commit()
    series = await stats.history(db, 7, now=NOW)
    assert len(series) <= stats.SERIES_POINTS + 1 and series[-1].taken_at == NOW  # a few hundred points, ending now
    assert series == sorted(series, key=lambda s: s.taken_at)


class Redis:
    def __init__(self):
        self.data = {}

    async def get(self, key):
        return self.data.get(key)

    async def set(self, key, value):
        self.data[key] = value

    async def info(self, section):
        return {"used_memory": 12_345_678}


async def test_a_sample_is_taken_every_few_minutes_not_every_round(db) -> None:
    import contextlib

    @contextlib.asynccontextmanager
    async def factory():
        yield db

    redis = Redis()
    assert await stats.sample_if_due(redis, factory, now=1000.0) is True
    assert await stats.sample_if_due(redis, factory, now=1060.0) is False  # a minute later: not yet
    assert await stats.sample_if_due(redis, factory, now=1000.0 + 5 * 60) is True
    assert len(list(await db.scalars(select(ServerSample)))) == 2
    assert (await db.scalar(select(ServerSample.redis_bytes))) == 12_345_678


# ---- the alerts ----


async def test_the_owner_is_told_when_it_is_time_to_expand(db, monkeypatch) -> None:
    import contextlib

    @contextlib.asynccontextmanager
    async def factory():
        yield db

    monkeypatch.setattr(monitor, "SessionFactory", factory)
    s = get_settings()
    monkeypatch.setattr(s, "monitor_disk_warn_percent", 80)
    monkeypatch.setattr(s, "monitor_disk_max_percent", 90)

    async def full(db_, redis):
        return snap(disk_used=83 * GB)

    monkeypatch.setattr(monitor.server_stats, "full_snapshot", full)
    results = {r.name: r for r in await monitor.check_capacity(Redis())}
    assert results["memory"].ok and results["load"].ok  # nothing urgent
    assert not results["capacity"].ok
    assert "time to plan a bigger server" in results["capacity"].detail and "83% full" in results["capacity"].detail

    async def critical(db_, redis):
        return snap(mem_available=int(0.3 * GB), load=(4, 4, 5))

    monkeypatch.setattr(monitor.server_stats, "full_snapshot", critical)
    results = {r.name: r for r in await monitor.check_capacity(Redis())}
    assert not results["memory"].ok and "in use" in results["memory"].detail
    assert not results["load"].ok and "per core" in results["load"].detail

    async def fine(db_, redis):
        return snap()

    monkeypatch.setattr(monitor.server_stats, "full_snapshot", fine)
    assert all(r.ok for r in await monitor.check_capacity(Redis()))

    async def broken(db_, redis):
        raise RuntimeError("database down")

    monkeypatch.setattr(monitor.server_stats, "full_snapshot", broken)
    assert await monitor.check_capacity(Redis()) == []  # an unreadable server is not reported as full


# ---- the API ----


@pytest.fixture
async def world(db):
    owner, admin, user = (
        User(email="o@x.io", role=UserRole.OWNER),
        User(email="a@x.io", role=UserRole.ADMIN),
        User(email="u@x.io"),
    )
    db.add_all([owner, admin, user])
    await db.commit()
    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_redis] = lambda: Redis()
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type("W", (), dict(c=client, owner=owner, admin=admin, user=user, db=db))


def auth(user):
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


async def test_only_the_owner_sees_the_server(world) -> None:
    w = world
    assert (await w.c.get("/api/v1/admin/server")).status_code == 401
    assert (await w.c.get("/api/v1/admin/server", headers=auth(w.user))).status_code == 403
    assert (
        await w.c.get("/api/v1/admin/server", headers=auth(w.admin))
    ).status_code == 403  # an admin is not the owner


async def test_the_owner_gets_the_state_the_trend_and_the_verdict(world) -> None:
    w = world
    now = datetime.now(UTC)
    for h in range(0, 48, 2):  # two days of samples, the disk growing
        used = int((60 - h * 0.1) * GB)
        w.db.add(
            ServerSample(
                taken_at=now - timedelta(hours=h), disk_total=100 * GB, disk_used=used, mem_total=8 * GB,
                mem_available=4 * GB, cpus=2, load15=0.5, db_bytes=GB, accounts_active=7,
            )
        )  # fmt: skip
    await w.db.commit()
    r = await w.c.get("/api/v1/admin/server?days=3", headers=auth(w.owner))
    assert r.status_code == 200, r.text
    body = r.json()
    assert (
        body["verdict"] in ("ok", "warn", "critical")
        and body["disk"]["total"] > 0
        and 0 <= body["disk"]["percent"] <= 100
    )
    assert body["forecast"] is not None and body["forecast"]["bytes_per_day"] > 0  # growing at ~2.4 GB a day
    assert (
        len(body["series"]) == 24
        and body["series"][-1]["mem_percent"] == 50.0
        and body["series"][0]["load_per_cpu"] == 0.25
    )
    assert body["samples_since"] is not None and body["redis_bytes"] == 12_345_678
    assert {"disk_warn", "disk_critical", "forecast_warn_days"} <= set(body["thresholds"])
    assert isinstance(body["alerts_enabled"], bool) and "database_tables" in body
    assert (await w.c.get("/api/v1/admin/server?days=99", headers=auth(w.owner))).status_code == 422
