"""How loaded the server is and when to expand it (owner, admin area): a live snapshot of the disk, memory, CPU load,
the database and Redis, samples recorded over time, a forecast of when the disk fills up, and a verdict with reasons.

Inside Docker `/proc` and the root disk show the host (the containers share its kernel), which is what matters here."""

import os
import shutil
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import ServerSample, TgAccount
from app.models.enums import AccountStatus

SAMPLE_KEY = "monitor:server_sample_at"
KEEP_DAYS = 35
FORECAST_WINDOW = timedelta(days=7)
FORECAST_MIN_SPAN = timedelta(hours=6)  # less history than this says nothing about growth
FORECAST_MIN_POINTS = 12
SERIES_POINTS = 240  # what the chart gets at most
GB = 1024**3


# ---- reading the host ----


def parse_meminfo(content: str) -> dict[str, int]:
    """/proc/meminfo -> bytes: total, available (what can be used without swapping), swap_total, swap_used."""
    values = {}
    for line in content.splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if parts:
            values[name.strip()] = int(parts[0]) * 1024  # the file is in kB
    total = values.get("MemTotal", 0)
    available = values.get("MemAvailable", values.get("MemFree", 0))
    swap_total = values.get("SwapTotal", 0)
    return {
        "total": total,
        "available": available,
        "swap_total": swap_total,
        "swap_used": max(swap_total - values.get("SwapFree", 0), 0),
    }


def parse_loadavg(content: str) -> tuple[float, float, float]:
    one, five, fifteen = content.split()[:3]
    return float(one), float(five), float(fifteen)


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text()
    except OSError:  # not Linux (a developer's laptop): the numbers are simply not there
        return None


@dataclass(slots=True)
class Snapshot:
    taken_at: datetime
    disk_total: int
    disk_used: int
    mem_total: int | None = None
    mem_available: int | None = None
    swap_total: int | None = None
    swap_used: int | None = None
    load: tuple[float, float, float] | None = None
    cpus: int = 1
    uptime_seconds: int | None = None
    db_bytes: int | None = None
    db_tables: list[tuple[str, int]] = field(default_factory=list)
    redis_bytes: int | None = None
    accounts_total: int = 0
    accounts_active: int = 0

    @property
    def disk_percent(self) -> float:
        return self.disk_used * 100 / self.disk_total if self.disk_total else 0.0

    @property
    def mem_percent(self) -> float | None:
        if not self.mem_total or self.mem_available is None:
            return None
        return (self.mem_total - self.mem_available) * 100 / self.mem_total

    @property
    def swap_percent(self) -> float | None:
        return self.swap_used * 100 / self.swap_total if self.swap_total else None

    @property
    def load_per_cpu(self) -> float | None:
        return self.load[2] / self.cpus if self.load else None  # the 15-minute load: a spike is not a reason


def host_snapshot(path: str = "/") -> Snapshot:
    """The parts that need no database: disk, memory, CPU, uptime."""
    usage = shutil.disk_usage(path)
    snap = Snapshot(taken_at=datetime.now(UTC), disk_total=usage.total, disk_used=usage.used, cpus=os.cpu_count() or 1)
    if (meminfo := _read("/proc/meminfo")) is not None:
        mem = parse_meminfo(meminfo)
        snap.mem_total, snap.mem_available = mem["total"], mem["available"]
        snap.swap_total, snap.swap_used = mem["swap_total"], mem["swap_used"]
    if (load := _read("/proc/loadavg")) is not None:
        snap.load = parse_loadavg(load)
    if (uptime := _read("/proc/uptime")) is not None:
        snap.uptime_seconds = int(float(uptime.split()[0]))
    return snap


async def full_snapshot(db: AsyncSession, redis: Any) -> Snapshot:
    """Adds what lives in the database and Redis."""
    snap = host_snapshot()
    try:
        snap.db_bytes = int(await db.scalar(text("SELECT pg_database_size(current_database())")) or 0)
        rows = await db.execute(
            text(
                "SELECT relname, pg_total_relation_size(oid) FROM pg_class "
                "WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace ORDER BY 2 DESC LIMIT 5"
            )
        )
        snap.db_tables = [(name, int(size)) for name, size in rows]
    except Exception:  # noqa: BLE001 - the rest of the picture is still useful
        await db.rollback()
    try:
        snap.redis_bytes = int((await redis.info("memory")).get("used_memory", 0))
    except Exception:  # noqa: BLE001
        pass
    snap.accounts_total = int(await db.scalar(select(func.count()).select_from(TgAccount)) or 0)
    snap.accounts_active = int(
        await db.scalar(
            select(func.count()).select_from(TgAccount).where(
                TgAccount.status.in_([AccountStatus.ACTIVE, AccountStatus.PAUSED])
            )
        )
        or 0
    )  # fmt: skip
    return snap


# ---- the trend ----


@dataclass(slots=True)
class Forecast:
    bytes_per_day: float
    days_left: float | None  # None = the disk is not growing


def disk_forecast(points: list[tuple[datetime, int]], disk_total: int) -> Forecast | None:
    """When the disk fills up if it keeps growing as in the last week: a least-squares line through the samples.
    None when there is too little history to say anything."""
    if len(points) < FORECAST_MIN_POINTS or points[-1][0] - points[0][0] < FORECAST_MIN_SPAN:
        return None
    t0 = points[0][0]
    xs = [(t - t0).total_seconds() / 86400 for t, _ in points]  # days
    ys = [float(u) for _, u in points]
    n = len(points)
    mean_x, mean_y = sum(xs) / n, sum(ys) / n
    var = sum((x - mean_x) ** 2 for x in xs)
    if var == 0:
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / var  # bytes per day
    if slope <= 0:
        return Forecast(slope, None)
    return Forecast(slope, max((disk_total - ys[-1]) / slope, 0.0))


async def record_sample(db: AsyncSession, snap: Snapshot) -> None:
    db.add(
        ServerSample(
            taken_at=snap.taken_at, disk_total=snap.disk_total, disk_used=snap.disk_used, mem_total=snap.mem_total,
            mem_available=snap.mem_available, swap_total=snap.swap_total, swap_used=snap.swap_used,
            load1=snap.load[0] if snap.load else None, load15=snap.load[2] if snap.load else None, cpus=snap.cpus,
            db_bytes=snap.db_bytes, redis_bytes=snap.redis_bytes, accounts_active=snap.accounts_active,
        )
    )  # fmt: skip
    await db.execute(delete(ServerSample).where(ServerSample.taken_at < snap.taken_at - timedelta(days=KEEP_DAYS)))
    await db.commit()


async def sample_if_due(redis: Any, db_factory: Any, now: float | None = None) -> bool:
    """Records a sample every `monitor_sample_minutes`; the time of the last one is kept in Redis, so several
    processes (or a restart) do not record twice."""
    now = now or time.time()
    every = get_settings().monitor_sample_minutes * 60
    last = await redis.get(SAMPLE_KEY)
    if last is not None and now - float(last) < every:
        return False
    await redis.set(SAMPLE_KEY, str(now))
    async with db_factory() as db:
        await record_sample(db, await full_snapshot(db, redis))
    return True


async def history(db: AsyncSession, days: int, now: datetime | None = None) -> list[ServerSample]:
    now = now or datetime.now(UTC)
    rows = list(
        await db.scalars(
            select(ServerSample)
            .where(ServerSample.taken_at >= now - timedelta(days=days))
            .order_by(ServerSample.taken_at)
        )
    )
    if len(rows) <= SERIES_POINTS:
        return rows
    step = len(rows) / SERIES_POINTS  # the chart needs a few hundred points, not every sample of a month
    return [rows[int(i * step)] for i in range(SERIES_POINTS)] + [rows[-1]]


async def forecast_for(db: AsyncSession, now: datetime | None = None) -> Forecast | None:
    now = now or datetime.now(UTC)
    rows = (
        await db.execute(
            select(ServerSample.taken_at, ServerSample.disk_used, ServerSample.disk_total)
            .where(ServerSample.taken_at >= now - FORECAST_WINDOW)
            .order_by(ServerSample.taken_at)
        )
    ).all()
    if not rows:
        return None
    return disk_forecast([(t, u) for t, u, _ in rows], rows[-1][2])


# ---- the verdict ----


@dataclass(slots=True)
class Reason:
    metric: str  # disk / memory / swap / load / forecast
    level: str  # warn / critical
    value: float
    limit: float


def assess(snap: Snapshot, forecast: Forecast | None) -> list[Reason]:
    """What says it is time to expand (warn) or that it is urgent (critical)."""
    s = get_settings()
    out: list[Reason] = []

    def check(metric: str, value: float | None, warn: float, crit: float) -> None:
        if value is None:
            return
        if value >= crit:
            out.append(Reason(metric, "critical", value, crit))
        elif value >= warn:
            out.append(Reason(metric, "warn", value, warn))

    check("disk", snap.disk_percent, s.monitor_disk_warn_percent, s.monitor_disk_max_percent)
    check("memory", snap.mem_percent, s.monitor_memory_warn_percent, s.monitor_memory_max_percent)
    # A full swap alone says little: Linux moves idle pages there after a peak (a nightly backup, a deploy) and leaves
    # them even when the memory is free again. It counts only while the memory itself is short.
    if snap.mem_percent is not None and snap.mem_percent >= s.monitor_memory_warn_percent:
        check("swap", snap.swap_percent, 30.0, 70.0)
    check("load", snap.load_per_cpu, s.monitor_load_warn, s.monitor_load_max)
    if forecast is not None and forecast.days_left is not None:
        if forecast.days_left <= s.monitor_forecast_max_days:
            out.append(Reason("forecast", "critical", forecast.days_left, s.monitor_forecast_max_days))
        elif forecast.days_left <= s.monitor_forecast_warn_days:
            out.append(Reason("forecast", "warn", forecast.days_left, s.monitor_forecast_warn_days))
    return out
