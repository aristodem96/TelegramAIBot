"""When a global owner task runs next (ADR-036). Pure functions: datetimes are timezone-aware, results in UTC."""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.models import OwnerTask
from app.models.enums import OwnerScheduleKind

MIN_INTERVAL_MINUTES = 5


class OwnerScheduleError(ValueError):
    pass


def parse_daily_time(value: str | None) -> time:
    try:
        hours, minutes = (int(p) for p in (value or "").split(":"))
        return time(hours, minutes)
    except ValueError as exc:
        raise OwnerScheduleError("daily_time must be HH:MM") from exc


def in_window(moment: datetime, tz: ZoneInfo, window_from: int | None, window_to: int | None) -> bool:
    if window_from is None or window_to is None:
        return True
    return window_from <= moment.astimezone(tz).hour < window_to


def fit_window(moment: datetime, tz: ZoneInfo, window_from: int | None, window_to: int | None) -> datetime:
    """`moment` if it is inside the daily hour window, otherwise the start of the next window."""
    if in_window(moment, tz, window_from, window_to):
        return moment
    assert window_from is not None
    local = moment.astimezone(tz)
    day = local.date() if local.hour < window_from else local.date() + timedelta(days=1)
    return datetime.combine(day, time(window_from), tz)


def validate(task: OwnerTask) -> None:
    if task.schedule_kind == OwnerScheduleKind.DAILY:
        parse_daily_time(task.daily_time)
    if task.schedule_kind == OwnerScheduleKind.INTERVAL and (task.interval_minutes or 0) < MIN_INTERVAL_MINUTES:
        raise OwnerScheduleError(f"interval_minutes must be at least {MIN_INTERVAL_MINUTES}")
    if (task.window_from is None) != (task.window_to is None):
        raise OwnerScheduleError("Give both ends of the hour window")
    if task.window_from is not None and not (0 <= task.window_from < task.window_to <= 24):  # type: ignore[operator]
        raise OwnerScheduleError("The hour window must be inside one day: 0 <= from < to <= 24")
    if task.delay_min < 0 or task.delay_max < task.delay_min:
        raise OwnerScheduleError("The delay between accounts must be 0 <= from <= to")
    try:
        ZoneInfo(task.timezone)
    except (KeyError, ValueError) as exc:
        raise OwnerScheduleError("Unknown time zone") from exc


def next_run_at(task: OwnerTask, after: datetime) -> datetime | None:
    """The first run strictly after `after` (a one-time task: its start, once). None = no more runs."""
    tz = ZoneInfo(task.timezone)
    if task.start_at and after < task.start_at:
        after = task.start_at - timedelta(microseconds=1)
    result: datetime | None
    if task.schedule_kind == OwnerScheduleKind.ONCE:
        result = None if task.runs_count else (task.start_at or after)
    elif task.schedule_kind == OwnerScheduleKind.DAILY:
        at = parse_daily_time(task.daily_time)
        local = after.astimezone(tz)
        result = datetime.combine(local.date(), at, tz)
        if result <= after:
            result = datetime.combine(local.date() + timedelta(days=1), at, tz)
    else:
        step = timedelta(minutes=task.interval_minutes or MIN_INTERVAL_MINUTES)
        if task.last_run_at is None:
            result = after + timedelta(microseconds=1) if task.start_at is None else max(task.start_at, after)
        else:
            result = task.last_run_at + step
            if result <= after:  # missed runs (worker was down): continue from now, no burst
                result = after + step
        result = fit_window(result, tz, task.window_from, task.window_to)
    if result is None or (task.ends_at and result > task.ends_at):
        return None
    return result.astimezone(UTC)
