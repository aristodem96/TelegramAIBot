"""Watching the running service from outside the worker (ADR-029): checks, and alerts to the owner in Telegram when
something starts or stops failing. A check that keeps failing is mentioned again every `monitor_repeat_hours`."""

import logging
import shutil
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.session import SessionFactory
from app.models import Publication
from app.models.enums import PublicationStatus
from app.services import server_stats
from app.workers import queues

log = logging.getLogger("monitor")

STATE_KEY = "monitor:alerts"  # Redis hash: check name -> JSON {"since": ts, "told": ts}
OVERDUE_AFTER = timedelta(minutes=10)


@dataclass(frozen=True)
class Result:
    name: str
    ok: bool
    detail: str = ""


# ---- checks: each returns a Result and never raises ----


async def check_api(http: httpx.AsyncClient) -> Result:
    url = get_settings().monitor_api_url
    try:
        response = await http.get(url, timeout=8)
        ok = response.status_code == 200
        return Result("api", ok, "" if ok else f"/health answered {response.status_code}")
    except httpx.HTTPError as exc:
        return Result("api", False, f"/health is unreachable: {type(exc).__name__}")


async def check_worker(redis: Any) -> list[Result]:
    """Redis itself and, when it answers, the heartbeat of every worker process (a Redis outage must not look like a
    dead worker). With several processes (ADR-068) the alert names the silent ones."""
    names = queues.all_queues()
    try:
        silent = [n for n, name in enumerate(names, start=1) if not await redis.exists(f"{name}:health-check")]
    except Exception as exc:  # noqa: BLE001
        return [Result("redis", False, f"Redis does not answer: {type(exc).__name__}")]
    if not silent:
        return [Result("redis", True), Result("worker", True)]
    if len(names) == 1:
        detail = "the worker has not reported for a while"
    else:
        detail = f"worker process {', '.join(map(str, silent))} of {len(names)} has not reported for a while"
    return [Result("redis", True), Result("worker", False, detail)]


async def check_queue(redis: Any) -> Result:
    limit = get_settings().monitor_queue_max
    try:
        length = sum([int(await redis.zcard(name)) for name in queues.all_queues()])
    except Exception:  # noqa: BLE001 - Redis trouble is reported by the worker check
        return Result("queue", True)
    return Result(
        "queue", length <= limit, f"{length} tasks wait in the queue (limit {limit})" if length > limit else ""
    )


async def check_overdue(now: datetime | None = None) -> list[Result]:
    """The database and, when it answers, the sends that wait too long."""
    limit = get_settings().monitor_overdue_max
    now = now or datetime.now(UTC)
    try:
        async with SessionFactory() as db:
            overdue = await db.scalar(
                select(func.count()).select_from(Publication).where(
                    Publication.status.in_([PublicationStatus.PENDING, PublicationStatus.RETRY]),
                    Publication.scheduled_at < now - OVERDUE_AFTER,
                )
            ) or 0  # fmt: skip
    except Exception as exc:  # noqa: BLE001
        return [Result("database", False, f"the database does not answer: {type(exc).__name__}")]
    late = overdue >= limit
    detail = f"{overdue} sends wait for more than 10 minutes" if late else ""
    return [Result("database", True), Result("overdue", not late, detail)]


def check_backup(now: float | None = None) -> Result:
    settings = get_settings()
    marker = Path(settings.monitor_backup_marker)
    if not marker.parent.exists():
        return Result("backup", True)  # no backup volume in this setup: nothing to watch
    age_hours = ((now or time.time()) - marker.stat().st_mtime) / 3600 if marker.exists() else None
    if age_hours is None:
        return Result("backup", False, "there is no successful backup yet")
    ok = age_hours <= settings.monitor_backup_max_hours
    return Result("backup", ok, "" if ok else f"the last successful backup is {age_hours:.0f} hours old")


def check_disk(path: str = "/") -> Result:
    usage = shutil.disk_usage(path)
    percent = usage.used * 100 / usage.total
    limit = get_settings().monitor_disk_max_percent
    return Result(
        "disk", percent < limit, f"the disk is {percent:.0f}% full (limit {limit}%)" if percent >= limit else ""
    )


def describe(reason: server_stats.Reason) -> str:
    """One reason in words, for the alert (and the same wording is what the owner sees in the panel)."""
    v = reason.value
    return {
        "disk": f"the disk is {v:.0f}% full",
        "memory": f"memory is {v:.0f}% in use",
        "swap": f"swap is {v:.0f}% in use (the memory is already short)",
        "load": f"the CPU load is {v:.1f} per core over 15 minutes",
        "forecast": f"at the current growth the disk fills up in about {v:.0f} days",
    }[reason.metric]


async def check_capacity(redis: Any) -> list[Result]:
    """Memory and CPU load (urgent lines) and the verdict "it is time to expand the server" (the earlier, calmer line).
    The disk's urgent line is `check_disk`. A server that cannot be read is not reported as full."""
    try:
        async with SessionFactory() as db:
            snap = await server_stats.full_snapshot(db, redis)
            forecast = await server_stats.forecast_for(db)
    except Exception as exc:  # noqa: BLE001
        log.info("capacity not read: %s", type(exc).__name__)
        return []
    reasons = server_stats.assess(snap, forecast)

    def urgent(*metrics: str) -> list[server_stats.Reason]:
        return [r for r in reasons if r.metric in metrics and r.level == "critical"]

    memory, load = urgent("memory", "swap"), urgent("load")
    results = [
        Result("memory", not memory, "; ".join(describe(r) for r in memory)),
        Result("load", not load, "; ".join(describe(r) for r in load)),
    ]
    if reasons:
        what = "; ".join(describe(r) for r in reasons)
        results.append(Result("capacity", False, f"time to plan a bigger server: {what}"))
    else:
        results.append(Result("capacity", True))
    return results


async def run_checks(redis: Any, http: httpx.AsyncClient) -> list[Result]:
    return [
        await check_api(http),
        *await check_worker(redis),
        await check_queue(redis),
        *await check_overdue(),
        check_backup(),
        check_disk(),
        *await check_capacity(redis),
    ]


# ---- alert state ----

TITLES = {
    "api": "API",
    "redis": "Redis",
    "worker": "Worker",
    "queue": "Task queue",
    "overdue": "Overdue sends",
    "database": "Database",
    "backup": "Backup",
    "disk": "Disk",
    "memory": "Memory",
    "load": "CPU load",
    "capacity": "Server capacity",
}


async def alerts_for(redis: Any, results: list[Result], now: float | None = None) -> list[str]:
    """Texts to send: a check that began failing, one that recovered, and a reminder for one that keeps failing.
    The state lives in Redis, so a restart of the monitor does not repeat old alerts."""
    import json

    now = now or time.time()
    repeat = get_settings().monitor_repeat_hours * 3600
    texts: list[str] = []
    for result in results:
        raw = await redis.hget(STATE_KEY, result.name)
        state = json.loads(raw) if raw else None
        title = TITLES.get(result.name, result.name)
        if not result.ok and state is None:
            texts.append(f"🔴 {title}: {result.detail}")
            await redis.hset(STATE_KEY, result.name, json.dumps({"since": now, "told": now}))
        elif not result.ok and state is not None and now - state["told"] >= repeat:
            hours = (now - state["since"]) / 3600
            texts.append(f"🔴 {title} is still failing ({hours:.0f} h): {result.detail}")
            await redis.hset(STATE_KEY, result.name, json.dumps({"since": state["since"], "told": now}))
        elif result.ok and state is not None:
            texts.append(f"🟢 {title} is back to normal")
            await redis.hdel(STATE_KEY, result.name)
    return texts


Sender = Callable[[str], Awaitable[None]]


def telegram_sender(http: httpx.AsyncClient) -> Sender | None:
    """Sends to the owner through the alert bot; `None` when no bot is configured (alerts go to the log only)."""
    settings = get_settings()
    if not settings.alert_bot_token or not settings.alert_chat_id:
        return None
    url = f"https://api.telegram.org/bot{settings.alert_bot_token.get_secret_value()}/sendMessage"

    async def send(text: str) -> None:
        try:
            response = await http.post(
                url, json={"chat_id": settings.alert_chat_id, "text": f"TGAIBot\n{text}"}, timeout=15
            )
            if response.status_code != 200:
                log.warning(
                    "the alert was not delivered: HTTP %s", response.status_code
                )  # the token is not in the message
        except httpx.HTTPError as exc:
            log.warning("the alert was not delivered: %s", type(exc).__name__)

    return send


async def tick(redis: Any, http: httpx.AsyncClient, send: Sender | None) -> list[str]:
    try:
        await server_stats.sample_if_due(redis, SessionFactory)  # the trend behind the owner's "Server" tab
    except Exception as exc:  # noqa: BLE001 - a missed sample is not an incident
        log.info("server sample not recorded: %s", type(exc).__name__)
    results = await run_checks(redis, http)
    texts = await alerts_for(redis, results)
    for text in texts:
        log.warning(text)
        if send:
            await send(text)
    return texts
