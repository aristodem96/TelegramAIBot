"""Campaign schedule math. Pure functions: all datetimes are timezone-aware, results in UTC."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from cronsim import CronSim, CronSimError

from app.models.enums import ScheduleType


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
    interval_minutes: int | None = None,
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
        if not interval_minutes or interval_minutes < 1:
            raise ScheduleError("interval_minutes must be >= 1")
        step = timedelta(minutes=interval_minutes)
        if last_run_at is None:
            result = starts_at if starts_at and starts_at > after else after
        else:
            result = last_run_at + step
            if result <= after:  # missed runs (worker was down): do not burst, continue from now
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
