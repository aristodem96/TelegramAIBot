"""How loaded the server is and when to expand it (owner only): disk, memory, CPU load, database, a trend and a verdict.
The same thresholds make the monitor tell the owner in Telegram (`services/monitor.py`)."""

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.api.deps import Db, Owner, RedisDep
from app.core.config import get_settings
from app.models import ServerSample
from app.schemas.server import (
    ForecastOut,
    LoadOut,
    ReasonOut,
    SamplePoint,
    ServerOut,
    TableSize,
    Thresholds,
    Usage,
)
from app.services import server_stats as stats

router = APIRouter(prefix="/server", tags=["admin"])


def _point(s: ServerSample) -> SamplePoint:
    mem = (s.mem_total - s.mem_available) * 100 / s.mem_total if s.mem_total and s.mem_available is not None else None
    per_cpu = s.load15 / s.cpus if s.load15 is not None and s.cpus else None
    return SamplePoint(
        at=s.taken_at, disk_percent=s.disk_used * 100 / s.disk_total if s.disk_total else 0.0, mem_percent=mem,
        load_per_cpu=per_cpu, db_bytes=s.db_bytes, accounts_active=s.accounts_active,
    )  # fmt: skip


@router.get("")
async def server_status(owner: Owner, db: Db, redis: RedisDep, days: int = Query(default=7, ge=1, le=35)) -> ServerOut:
    """The state now, the trend over `days` days and the verdict. 403 for an admin who is not the owner."""
    snap = await stats.full_snapshot(db, redis)
    forecast = await stats.forecast_for(db)
    reasons = stats.assess(snap, forecast)
    settings = get_settings()
    oldest = await db.scalar(select(func.min(ServerSample.taken_at)))
    series = await stats.history(db, days)
    load = None
    if snap.load:
        load = LoadOut(
            load1=snap.load[0], load5=snap.load[1], load15=snap.load[2], cpus=snap.cpus,
            per_cpu=snap.load_per_cpu or 0.0,
        )  # fmt: skip
    verdict = "critical" if any(r.level == "critical" for r in reasons) else "warn" if reasons else "ok"
    return ServerOut(
        taken_at=snap.taken_at,
        verdict=verdict,
        reasons=[ReasonOut(metric=r.metric, level=r.level, value=r.value, limit=r.limit) for r in reasons],
        disk=Usage(total=snap.disk_total, used=snap.disk_used, percent=snap.disk_percent),
        memory=Usage(
            total=snap.mem_total, used=snap.mem_total - (snap.mem_available or 0), percent=snap.mem_percent or 0.0
        )
        if snap.mem_total
        else None,
        swap=Usage(total=snap.swap_total, used=snap.swap_used or 0, percent=snap.swap_percent or 0.0)
        if snap.swap_total
        else None,
        load=load,
        uptime_seconds=snap.uptime_seconds,
        database_bytes=snap.db_bytes,
        database_tables=[TableSize(name=n, bytes=b) for n, b in snap.db_tables],
        redis_bytes=snap.redis_bytes,
        accounts_total=snap.accounts_total,
        accounts_active=snap.accounts_active,
        forecast=ForecastOut(bytes_per_day=forecast.bytes_per_day, days_left=forecast.days_left) if forecast else None,
        samples_since=oldest,
        series=[_point(s) for s in series],
        thresholds=Thresholds(
            disk_warn=settings.monitor_disk_warn_percent,
            disk_critical=settings.monitor_disk_max_percent,
            memory_warn=settings.monitor_memory_warn_percent,
            memory_critical=settings.monitor_memory_max_percent,
            load_warn=settings.monitor_load_warn,
            load_critical=settings.monitor_load_max,
            forecast_warn_days=settings.monitor_forecast_warn_days,
            forecast_critical_days=settings.monitor_forecast_max_days,
        ),
        alerts_enabled=bool(settings.alert_bot_token and settings.alert_chat_id),
    )
