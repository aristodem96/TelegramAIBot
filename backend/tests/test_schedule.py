from datetime import UTC, datetime, timedelta

import pytest

from app.models.enums import ScheduleType
from app.services.posting.schedule import ScheduleError, next_run

NOW = datetime(2026, 11, 5, 10, 0, tzinfo=UTC)


def test_once() -> None:
    at = NOW + timedelta(hours=1)
    assert next_run(ScheduleType.ONCE, NOW, run_at=at) == at
    assert next_run(ScheduleType.ONCE, NOW, run_at=at, last_run_at=at) is None


def test_interval_first_and_next() -> None:
    assert next_run(ScheduleType.INTERVAL, NOW, interval_seconds=1800) == NOW
    assert next_run(ScheduleType.INTERVAL, NOW, interval_seconds=1800, last_run_at=NOW) == NOW + timedelta(minutes=30)


def test_interval_after_downtime_does_not_burst() -> None:
    last = NOW - timedelta(hours=5)
    assert next_run(ScheduleType.INTERVAL, NOW, interval_seconds=1800, last_run_at=last) == NOW + timedelta(minutes=30)


def test_cron_in_timezone() -> None:
    # 10:00 UTC = 12:00 Kyiv; next "0 18 * * *" Kyiv = 16:00 UTC
    result = next_run(ScheduleType.CRON, NOW, cron="0 18 * * *", timezone="Europe/Kyiv")
    assert result == datetime(2026, 11, 5, 16, 0, tzinfo=UTC)


def test_starts_and_ends() -> None:
    starts = NOW + timedelta(days=1)
    assert next_run(ScheduleType.INTERVAL, NOW, interval_seconds=600, starts_at=starts) == starts
    assert next_run(ScheduleType.CRON, NOW, cron="0 18 * * *", ends_at=NOW + timedelta(hours=1)) is None


def test_invalid() -> None:
    with pytest.raises(ScheduleError):
        next_run(ScheduleType.CRON, NOW, cron="not a cron")
    with pytest.raises(ScheduleError):
        next_run(ScheduleType.INTERVAL, NOW, interval_seconds=0)


def test_interval_is_counted_in_seconds_with_a_30_second_floor() -> None:
    from app.services.posting.schedule import MIN_INTERVAL_SECONDS

    assert MIN_INTERVAL_SECONDS == 30
    assert next_run(ScheduleType.INTERVAL, NOW, interval_seconds=30, last_run_at=NOW) == NOW + timedelta(seconds=30)
    with pytest.raises(ScheduleError):
        next_run(ScheduleType.INTERVAL, NOW, interval_seconds=29)


def test_the_worker_looks_at_campaigns_at_least_as_often_as_the_shortest_interval() -> None:
    from app.services.posting.schedule import MIN_INTERVAL_SECONDS, TICK_SECONDS
    from app.workers.tg_worker import WorkerSettings

    assert TICK_SECONDS <= MIN_INTERVAL_SECONDS
    tick = next(job for job in WorkerSettings.cron_jobs if job.name.endswith("tick"))
    assert tick.second == set(range(0, 60, TICK_SECONDS))
