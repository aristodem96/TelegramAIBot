"""Campaign schedule math. Pure functions: all datetimes are timezone-aware, results in UTC."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from cronsim import CronSim, CronSimError

from app.models.enums import ScheduleType

# The planner looks at campaigns every TICK_SECONDS (workers/tg_worker.py), so a shorter interval could not be kept;
# and posting more often than every 30 s only invites FloodWait / spam blocks.
MIN_INTERVAL_SECONDS = 30
MAX_INTERVAL_SECONDS = 365 * 24 * 3600
TICK_SECONDS = 30


class ScheduleError(ValueError):
    pass


def validate_cron(expr: str) -> None:
    try:
        CronSim(expr, datetime.now(UTC))
    except CronSimError as exc:
        raise ScheduleError(f"Invalid cron expression: {exc}") from exc


def next_run(
    schedule_type: ScheduleType,
    after: datetime,
    *,
    run_at: datetime | None = None,
    interval_seconds: int | None = None,
    cron: str | None = None,
    timezone: str = "UTC",
    starts_at: datetime | None = None,
    ends_at: datetime | None = None,
    last_run_at: datetime | None = None,
) -> datetime | None:
    """First run time strictly after `after` (or at/after starts_at). None = no more runs."""
    if starts_at and after < starts_at:
        after = starts_at - timedelta(microseconds=1)

    result: datetime | None
    if schedule_type == ScheduleType.ONCE:
        if run_at is None:
            raise ScheduleError("run_at is required for a one-time campaign")
        result = run_at if last_run_at is None else None
    elif schedule_type == ScheduleType.INTERVAL:
        if not interval_seconds or interval_seconds < MIN_INTERVAL_SECONDS:
            raise ScheduleError(f"interval_seconds must be >= {MIN_INTERVAL_SECONDS}")
        step = timedelta(seconds=interval_seconds)
        if last_run_at is None:
            result = starts_at if starts_at and starts_at > after else after
        else:
            result = last_run_at + step
            if result <= after:  # missed runs (worker was down): do not burst, continue from now
                result = after + step
    elif schedule_type == ScheduleType.CONTINUOUS:
        # Looked at every tick: chats whose gap since the account's last post there has passed become due.
        if not interval_seconds or interval_seconds < MIN_INTERVAL_SECONDS:
            raise ScheduleError(f"interval_seconds must be >= {MIN_INTERVAL_SECONDS}")
        step = timedelta(seconds=TICK_SECONDS)
        if last_run_at is None:
            result = starts_at if starts_at and starts_at > after else after
        else:
            result = last_run_at + step
            if result <= after:
                result = after + step
    elif schedule_type == ScheduleType.CRON:
        if not cron:
            raise ScheduleError("cron expression is required")
        try:
            it = CronSim(cron, after.astimezone(ZoneInfo(timezone)))
            result = next(it)
        except CronSimError as exc:
            raise ScheduleError(f"Invalid cron expression: {exc}") from exc
    else:  # pragma: no cover
        raise ScheduleError(f"Unknown schedule type {schedule_type}")

    if result is None or (ends_at and result > ends_at):
        return None
    return result.astimezone(UTC)


def shortest_gap_seconds(
    schedule_type: ScheduleType,
    *,
    interval_seconds: int | None = None,
    cron: str | None = None,
    timezone: str = "UTC",
    now: datetime | None = None,
    samples: int = 60,
) -> int | None:
    """The shortest time between two runs of a repeating schedule (None: one-time / unknown). For cron it is the
    smallest gap among the next `samples` runs (`* * * * *` -> 60 s, `0 9 * * 1-5` -> a day)."""
    if schedule_type in (ScheduleType.INTERVAL, ScheduleType.CONTINUOUS):
        return interval_seconds
    if schedule_type != ScheduleType.CRON or not cron:
        return None
    start = (now or datetime.now(UTC)).astimezone(ZoneInfo(timezone))
    try:
        runs = []
        for run in CronSim(cron, start):
            runs.append(run)
            if len(runs) > samples:
                break
    except CronSimError as exc:
        raise ScheduleError(f"Invalid cron expression: {exc}") from exc
    gaps = [int((b - a).total_seconds()) for a, b in zip(runs, runs[1:], strict=False)]
    return min(gaps) if gaps else None
