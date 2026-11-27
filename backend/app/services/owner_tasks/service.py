"""Global tasks of the service owner (ADR-036): executors, runs, items and their control.

A run is one pass over the task's accounts: one item per account, spaced by the task's delay. AI texts are written for
the whole run first (`texts.prepare_run`), then the items are scheduled from that moment. The worker sends every item
with an urgent use of the account (ClientPool), ahead of the user's own work."""

import random
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Select, func, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OwnerTask, OwnerTaskItem, OwnerTaskRun, Plan, Subscription, TgAccount
from app.models.enums import (
    AccountStatus,
    OwnerContentKind,
    OwnerItemStatus,
    OwnerRunStatus,
    OwnerScheduleKind,
    OwnerTaskStatus,
    SpamStatus,
)
from app.services.owner_tasks.schedule import next_run_at
from app.services.telegram.accounts import ADMIN_PAUSE
from app.services.telegram.freeze import FROZEN
from app.services.telegram.sent_check import not_in_flight

# An item waits a Telegram pause of its account (FloodWait) at most this long from the start of its run.
RUN_DEADLINE = timedelta(hours=24)
OPEN_ITEM = (OwnerItemStatus.WAITING, OwnerItemStatus.PENDING, OwnerItemStatus.RETRY)
EXECUTOR_MODES = ("all", "filter", "accounts")


def _now() -> datetime:
    return datetime.now(UTC)


# ---- executors ----


def executors_query(executors: dict[str, Any]) -> Select[tuple[TgAccount]]:
    """Accounts the task addresses: all, a filter (users, plans, Premium, phone country) or chosen accounts."""
    query = select(TgAccount).where(TgAccount.status.in_((AccountStatus.ACTIVE, AccountStatus.PAUSED)))
    mode = executors.get("mode", "all")
    if mode == "accounts":
        return query.where(TgAccount.id.in_(executors.get("account_ids") or [0]))
    if mode == "filter":
        if executors.get("user_ids"):
            query = query.where(TgAccount.user_id.in_(executors["user_ids"]))
        if executors.get("plan_codes"):
            plans = (
                select(Subscription.user_id)
                .join(Plan, Plan.id == Subscription.plan_id)
                .where(Plan.code.in_(executors["plan_codes"]), Subscription.active_until > func.now())
            )
            query = query.where(TgAccount.user_id.in_(plans))
        if executors.get("premium") is not None:
            query = query.where(TgAccount.is_premium.is_(bool(executors["premium"])))
        if executors.get("countries"):
            query = query.where(TgAccount.phone_country.in_([c.upper() for c in executors["countries"]]))
    return query


def skip_reason(account: TgAccount, now: datetime, deadline: datetime | None = None) -> str | None:
    """Why the account cannot take part now (None = it can). A pause of the administration does not count:
    the owner's task goes first; a Telegram pause is waited for when it ends before the run's deadline."""
    if account.status == AccountStatus.DEAD:
        return "ACCOUNT_DEAD"
    if account.status == AccountStatus.DISCONNECTED:
        return "ACCOUNT_DISCONNECTED"
    if account.last_error == FROZEN:  # Telegram froze it (ADR-065): read-only until an appeal wins
        return "ACCOUNT_FROZEN"
    if account.spam_status == SpamStatus.BLOCKED or (
        account.spam_status == SpamStatus.LIMITED and (account.spam_until is None or account.spam_until > now)
    ):
        return "SPAM_BLOCK"
    if telegram_pause(account, now) and deadline and account.paused_until and account.paused_until > deadline:
        return "ACCOUNT_PAUSED"
    return None


def telegram_pause(account: TgAccount, now: datetime) -> bool:
    return bool(
        account.status == AccountStatus.PAUSED
        and account.paused_until
        and account.paused_until > now
        and account.last_error != ADMIN_PAUSE
    )


async def preview_executors(db: AsyncSession, executors: dict[str, Any], now: datetime | None = None) -> dict[str, int]:
    now = now or _now()
    accounts = list(await db.scalars(executors_query(executors)))
    skipped = sum(skip_reason(a, now, now + RUN_DEADLINE) is not None for a in accounts)
    users = len({a.user_id for a in accounts})
    return {"accounts": len(accounts), "users": users, "skipped": skipped}


# ---- runs ----


async def due_tasks(db: AsyncSession, now: datetime) -> list[OwnerTask]:
    return list(
        await db.scalars(
            select(OwnerTask)
            .where(OwnerTask.status == OwnerTaskStatus.ACTIVE, OwnerTask.next_run_at <= now)
            .order_by(OwnerTask.next_run_at)
            .with_for_update(skip_locked=True)
        )
    )


def _schedule_items(items: list[OwnerTaskItem], start: datetime) -> None:
    for item in items:
        item.scheduled_at = start + timedelta(seconds=item.offset_seconds)
        item.status = OwnerItemStatus.PENDING


async def start_run(
    db: AsyncSession, task: OwnerTask, now: datetime, rng: random.Random | None = None
) -> OwnerTaskRun | None:
    """Open a run of a due task and move its next run. Returns the run (None if a previous run is still going)."""
    rng = rng or random.Random()
    busy = await db.scalar(
        select(OwnerTaskRun.id).where(
            OwnerTaskRun.task_id == task.id,
            OwnerTaskRun.status.in_((OwnerRunStatus.PREPARING, OwnerRunStatus.RUNNING)),
        )
    )
    task.last_run_at = now
    task.runs_count += 1
    task.next_run_at = next_run_at(task, now)
    if busy:  # a repeat while the previous pass still writes: skip it, the schedule goes on
        return None
    ai = task.content_kind == OwnerContentKind.AI
    run = OwnerTaskRun(
        task_id=task.id, status=OwnerRunStatus.PREPARING if ai else OwnerRunStatus.RUNNING, started_at=now
    )
    db.add(run)
    await db.flush()
    accounts = list(await db.scalars(executors_query(task.executors).order_by(TgAccount.id)))
    rng.shuffle(accounts)
    deadline = now + RUN_DEADLINE
    items: list[OwnerTaskItem] = []
    offset = 0
    for account in accounts:
        reason = skip_reason(account, now, deadline)
        item = OwnerTaskItem(run_id=run.id, task_id=task.id, account_id=account.id, attempts=0, joined=False)
        if reason:
            item.status, item.error_code = OwnerItemStatus.SKIPPED, reason
        else:
            item.status, item.offset_seconds = OwnerItemStatus.WAITING, offset
            offset += rng.randint(task.delay_min, task.delay_max)
            items.append(item)
        db.add(item)
    if not ai:
        _schedule_items(items, now)
    await db.flush()
    if not items:
        await close_run_if_finished(db, run.id, now)
    return run


async def items_of_run(db: AsyncSession, run_id: int, statuses: tuple[OwnerItemStatus, ...]) -> list[OwnerTaskItem]:
    return list(
        await db.scalars(
            select(OwnerTaskItem)
            .where(OwnerTaskItem.run_id == run_id, OwnerTaskItem.status.in_(statuses))
            .order_by(OwnerTaskItem.offset_seconds, OwnerTaskItem.id)
        )
    )


async def start_sending(db: AsyncSession, run: OwnerTaskRun, now: datetime) -> None:
    """Texts are ready: schedule the items from now on."""
    _schedule_items(await items_of_run(db, run.id, (OwnerItemStatus.WAITING,)), now)
    run.status = OwnerRunStatus.RUNNING
    await close_run_if_finished(db, run.id, now)


async def close_run_if_finished(db: AsyncSession, run_id: int, now: datetime) -> bool:
    run = await db.get(OwnerTaskRun, run_id)
    if run is None or run.status in (OwnerRunStatus.DONE, OwnerRunStatus.STOPPED):
        return False
    open_items = await db.scalar(
        select(func.count()).where(OwnerTaskItem.run_id == run_id, OwnerTaskItem.status.in_(OPEN_ITEM))
    )
    if open_items:
        return False
    run.status, run.finished_at = OwnerRunStatus.DONE, now
    task = await db.get(OwnerTask, run.task_id)
    if task and task.status == OwnerTaskStatus.ACTIVE and task.next_run_at is None:
        task.status = OwnerTaskStatus.DONE  # a one-time task, or a repeating one past its end date
    return True


async def preparing_runs(db: AsyncSession) -> list[int]:
    return list(await db.scalars(select(OwnerTaskRun.id).where(OwnerTaskRun.status == OwnerRunStatus.PREPARING)))


async def due_items(db: AsyncSession, now: datetime, ahead: timedelta, limit: int) -> list[OwnerTaskItem]:
    """Items to queue (sent at their `scheduled_at`); items whose run is over its deadline are skipped here."""
    expired = list(
        await db.scalars(
            select(OwnerTaskRun.id).where(
                OwnerTaskRun.status == OwnerRunStatus.RUNNING, OwnerTaskRun.started_at < now - RUN_DEADLINE
            )
        )
    )
    if expired:
        await db.execute(
            update(OwnerTaskItem)
            .where(OwnerTaskItem.run_id.in_(expired), OwnerTaskItem.status.in_(OPEN_ITEM))
            .values(status=OwnerItemStatus.SKIPPED, error_code="EXPIRED", error_text="Not sent within 24 hours")
        )
        for run_id in expired:
            await close_run_if_finished(db, run_id, now)
    return list(
        await db.scalars(
            select(OwnerTaskItem)
            .join(OwnerTask, OwnerTask.id == OwnerTaskItem.task_id)
            .where(
                OwnerTaskItem.status.in_((OwnerItemStatus.PENDING, OwnerItemStatus.RETRY)),
                OwnerTaskItem.scheduled_at <= now + ahead,
                OwnerTask.status == OwnerTaskStatus.ACTIVE,
                not_in_flight(OwnerTaskItem.send_started_at, now),  # its job is alive (ADR-067)
            )
            .order_by(OwnerTaskItem.scheduled_at)
            .limit(limit)
        )
    )


def keep_gaps(items: list[OwnerTaskItem], now: datetime) -> None:
    """Items queued late (the worker was busy or down, texts took long) keep the delays between accounts: the late
    part of each run moves to start now instead of going out all at once."""
    first_late: dict[int, int] = {}
    for item in sorted(items, key=lambda i: (i.run_id, i.offset_seconds)):
        if item.status != OwnerItemStatus.PENDING or item.scheduled_at is None or item.scheduled_at >= now:
            continue  # retries keep their time (the end of a FloodWait, slow mode)
        base = first_late.setdefault(item.run_id, item.offset_seconds)
        item.scheduled_at = now + timedelta(seconds=item.offset_seconds - base)


def item_job_id(item: OwnerTaskItem) -> str:
    stamp = int(item.scheduled_at.timestamp()) if item.scheduled_at else 0
    return f"owner_item:{item.id}:{item.attempts}:{stamp}"


# ---- control ----


async def _close_open_items(db: AsyncSession, where: Any, code: str, now: datetime) -> int:
    result = await db.execute(
        update(OwnerTaskItem)
        .where(where, OwnerTaskItem.status.in_(OPEN_ITEM))
        .values(status=OwnerItemStatus.SKIPPED, error_code=code, error_text="Stopped by the owner")
    )
    await db.execute(
        update(OwnerTaskRun)
        .where(
            OwnerTaskRun.status.in_((OwnerRunStatus.PREPARING, OwnerRunStatus.RUNNING)),
            OwnerTaskRun.id.in_(select(OwnerTaskItem.run_id).where(where).distinct()),
        )
        .values(status=OwnerRunStatus.STOPPED, finished_at=now)
    )
    return result.rowcount or 0  # type: ignore[attr-defined]


async def stop_task(db: AsyncSession, task: OwnerTask, now: datetime | None = None) -> int:
    now = now or _now()
    task.status, task.next_run_at = OwnerTaskStatus.STOPPED, None
    return await _close_open_items(db, OwnerTaskItem.task_id == task.id, "STOPPED", now)


async def stop_all(db: AsyncSession, now: datetime | None = None) -> tuple[int, int]:
    """Emergency stop: every task stops, nothing more is sent. Returns (tasks, items)."""
    now = now or _now()
    tasks = await db.execute(
        update(OwnerTask)
        .where(OwnerTask.status.in_((OwnerTaskStatus.ACTIVE, OwnerTaskStatus.PAUSED)))
        .values(status=OwnerTaskStatus.STOPPED, next_run_at=None)
    )
    items = await _close_open_items(db, true(), "STOPPED", now)
    await db.execute(
        update(OwnerTaskRun)
        .where(OwnerTaskRun.status.in_((OwnerRunStatus.PREPARING, OwnerRunStatus.RUNNING)))
        .values(status=OwnerRunStatus.STOPPED, finished_at=now)
    )
    return tasks.rowcount or 0, items  # type: ignore[attr-defined]


def pause_task(task: OwnerTask) -> None:
    """Items wait (they are not queued while the task is paused); no new runs."""
    task.status = OwnerTaskStatus.PAUSED


def resume_task(task: OwnerTask, now: datetime | None = None) -> None:
    """A run missed while paused is not made up: the schedule continues from now."""
    now = now or _now()
    task.status = OwnerTaskStatus.ACTIVE
    if task.schedule_kind == OwnerScheduleKind.ONCE:
        start = task.start_at if task.start_at and task.start_at > now else now
        task.next_run_at = None if task.runs_count else start
    elif task.next_run_at is None or task.next_run_at < now:
        task.next_run_at = next_run_at(task, now)
    if task.next_run_at is None and task.schedule_kind != OwnerScheduleKind.ONCE:
        task.status = OwnerTaskStatus.DONE


async def run_counts(db: AsyncSession, run_ids: list[int]) -> dict[int, dict[str, int]]:
    rows = await db.execute(
        select(OwnerTaskItem.run_id, OwnerTaskItem.status, func.count())
        .where(OwnerTaskItem.run_id.in_(run_ids or [0]))
        .group_by(OwnerTaskItem.run_id, OwnerTaskItem.status)
    )
    counts: dict[int, dict[str, int]] = {}
    for run_id, status, count in rows:
        counts.setdefault(run_id, {})[status.value] = count
    return counts
