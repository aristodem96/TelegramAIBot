from datetime import date, datetime

from pydantic import BaseModel

from app.schemas.common import ApiModel


class HealthModelVersionOut(ApiModel):
    version: str
    active: bool
    trained_at: datetime
    samples: int
    positives: int
    test_samples: int
    test_positives: int
    auc: float | None  # 0.5 = a coin, 1 = perfect: how well it ranks risky days above safe ones
    brier: float | None  # mean squared error of the risk: lower is better
    compared_version: str | None
    compared_auc: float | None
    compared_brier: float | None
    note: str | None


class HealthFactorOut(BaseModel):
    factor: str
    weight: float  # > 0 raises the risk, < 0 lowers it (on the model's own scale)


class HealthAdminOut(BaseModel):
    """Owner's view of the health model (ADR-063): how much it has learned and how well it predicts."""

    model_version: str
    learned: bool
    labelled: int  # snapshots with a known outcome
    positives: int  # ... with an incident
    samples_needed: int
    incidents_needed: int
    snapshots_today: int
    snapshots_total: int
    pending: int  # snapshots still waiting for their week to pass
    first_label_on: date | None  # when the oldest waiting snapshot gets its outcome
    ready_on: date | None  # roughly when `samples_needed` is reached at `per_day` (None: reached)
    per_day: int  # snapshots of the latest day: one per living account, what `ready_on` counts on
    next_training_at: datetime  # the worker's weekly attempt
    zones: dict[str, int]  # healthy / risk / critical / dead: accounts now
    factors: list[HealthFactorOut]  # of the model in use, biggest first
    versions: list[HealthModelVersionOut]  # the latest attempts, newest first
