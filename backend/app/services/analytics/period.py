"""The period a statistics request is for: UTC bounds, the user's time zone and the size of series buckets."""

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.services.errors import ServiceError

MAX_DAYS = 366
DEFAULT_DAYS = 7
HOURLY_UP_TO = timedelta(hours=48)  # a span this short is drawn by hours, a longer one by days


class InvalidPeriod(ServiceError):
    code = "INVALID_PERIOD"
    kind = "invalid"


@dataclass(frozen=True)
class Period:
    start: datetime  # inclusive, UTC
    end: datetime  # exclusive, UTC
    tz_name: str
    bucket: Literal["hour", "day"]

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.tz_name)


def zone_or_utc(name: str | None) -> tuple[ZoneInfo, str]:
    """The user's zone; a stored name the system no longer knows must not break the statistics."""
    try:
        return ZoneInfo(name or "UTC"), name or "UTC"
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return ZoneInfo("UTC"), "UTC"


def _local_midnight(day, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, time.min, tzinfo=tz).astimezone(UTC)


def resolve_period(
    date_from: datetime | None, date_to: datetime | None, tz_name: str | None, now: datetime | None = None
) -> Period:
    """Bounds from the query. Without them: the last 7 days up to the end of today in the user's time zone. A time
    without a zone is read in the user's zone."""
    tz, tz_name = zone_or_utc(tz_name)
    now = now or datetime.now(UTC)

    def aware(value: datetime) -> datetime:
        return (value.replace(tzinfo=tz) if value.tzinfo is None else value).astimezone(UTC)

    tomorrow = now.astimezone(tz).date() + timedelta(days=1)
    end = aware(date_to) if date_to else _local_midnight(tomorrow, tz)
    start = aware(date_from) if date_from else (end - timedelta(days=DEFAULT_DAYS) if date_to else None)
    if start is None:
        start = _local_midnight(tomorrow - timedelta(days=DEFAULT_DAYS), tz)
    if end <= start:
        raise InvalidPeriod("The end of the period must be after its start", params={"max_days": MAX_DAYS})
    if end - start > timedelta(days=MAX_DAYS):
        raise InvalidPeriod("The period is too long", params={"max_days": MAX_DAYS})
    return Period(start, end, tz_name, "hour" if end - start <= HOURLY_UP_TO else "day")


def bucket_key(value: datetime, bucket: str) -> str:
    return value.strftime("%Y-%m-%dT%H:00" if bucket == "hour" else "%Y-%m-%d")


def bucket_keys(period: Period) -> list[str]:
    """Every bucket of the period in the user's time zone, so a chart has no gaps."""
    local_start = period.start.astimezone(period.tz).replace(tzinfo=None)
    local_end = period.end.astimezone(period.tz).replace(tzinfo=None)
    if period.bucket == "hour":
        current, step = local_start.replace(minute=0, second=0, microsecond=0), timedelta(hours=1)
    else:
        current, step = local_start.replace(hour=0, minute=0, second=0, microsecond=0), timedelta(days=1)
    keys: dict[str, None] = {}  # an hour repeated by a DST change is one bucket
    while current < local_end:
        keys[bucket_key(current, period.bucket)] = None
        current += step
    return list(keys)
