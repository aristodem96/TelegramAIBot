from datetime import datetime

from pydantic import BaseModel


class Usage(BaseModel):
    total: int  # bytes
    used: int
    percent: float


class LoadOut(BaseModel):
    load1: float
    load5: float
    load15: float
    cpus: int
    per_cpu: float  # the 15-minute load per core: about 1.0 means every core is busy all the time


class TableSize(BaseModel):
    name: str
    bytes: int


class ReasonOut(BaseModel):
    metric: str  # disk / memory / swap / load / forecast
    level: str  # warn (time to plan an upgrade) / critical (urgent)
    value: float
    limit: float


class ForecastOut(BaseModel):
    bytes_per_day: float
    days_left: float | None  # null = the disk is not growing


class Thresholds(BaseModel):
    disk_warn: int
    disk_critical: int
    memory_warn: int
    memory_critical: int
    load_warn: float
    load_critical: float
    forecast_warn_days: int
    forecast_critical_days: int


class SamplePoint(BaseModel):
    at: datetime
    disk_percent: float
    mem_percent: float | None
    load_per_cpu: float | None
    db_bytes: int | None
    accounts_active: int | None


class ServerOut(BaseModel):
    taken_at: datetime
    verdict: str  # ok / warn / critical
    reasons: list[ReasonOut]
    disk: Usage
    memory: Usage | None  # null where the host cannot be read (not Linux)
    swap: Usage | None
    load: LoadOut | None
    uptime_seconds: int | None
    database_bytes: int | None
    database_tables: list[TableSize]
    redis_bytes: int | None
    accounts_total: int
    accounts_active: int
    forecast: ForecastOut | None
    samples_since: datetime | None  # the oldest sample: how much history the forecast has
    series: list[SamplePoint]
    thresholds: Thresholds
    alerts_enabled: bool  # the alert bot is configured: the owner is told in Telegram when it is time to expand
