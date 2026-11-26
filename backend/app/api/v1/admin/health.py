"""The health model in the admin area (owner only, ADR-063): what it has learned and how well it predicts, and a
training run on request (the worker trains it every Monday)."""

from datetime import UTC, datetime

from fastapi import APIRouter
from sqlalchemy import case, func, select

from app.api.deps import Db, Owner
from app.models import AccountHealthDay, HealthModel, TgAccount
from app.models.enums import AccountStatus
from app.schemas.analytics import ServiceLimitsOut
from app.schemas.health import HealthAdminOut, HealthFactorOut, HealthModelVersionOut
from app.services.health import training
from app.services.health.snapshots import INCIDENTS_NEEDED, labelling_dates, service_lines

router = APIRouter(prefix="/health", tags=["admin"])


async def _overview(db: Db) -> HealthAdminOut:
    model = await training.active_model(db)
    labelled = await db.scalar(select(func.count()).where(AccountHealthDay.label.is_not(None))) or 0
    positives = await db.scalar(select(func.count()).where(AccountHealthDay.label.is_(True))) or 0
    now = datetime.now(UTC)
    today = await db.scalar(select(func.count()).where(AccountHealthDay.day == now.date())) or 0
    pending = [
        (day, n)
        for day, n in await db.execute(
            select(AccountHealthDay.day, func.count())
            .where(AccountHealthDay.label.is_(None))
            .group_by(AccountHealthDay.day)
            .order_by(AccountHealthDay.day)
        )
    ]
    first_label_on, ready_on = labelling_dates(labelled, pending, training.MIN_SAMPLES, now.date())
    zone = case(
        (TgAccount.status == AccountStatus.DEAD, "dead"),
        (TgAccount.health_rating >= 70, "healthy"),
        (TgAccount.health_rating >= 40, "risk"),
        else_="critical",
    )
    zones = dict(
        (
            await db.execute(
                select(zone, func.count())
                .where(TgAccount.health_rating.is_not(None) | (TgAccount.status == AccountStatus.DEAD))
                .group_by(zone)
            )
        ).all()
    )
    versions = list(await db.scalars(select(HealthModel).order_by(HealthModel.id.desc()).limit(10)))
    return HealthAdminOut(
        model_version=model.version,
        learned=model.learned,
        labelled=labelled,
        positives=positives,
        samples_needed=training.MIN_SAMPLES,
        incidents_needed=INCIDENTS_NEEDED,
        snapshots_today=today,
        snapshots_total=labelled + sum(n for _, n in pending),
        pending=sum(n for _, n in pending),
        first_label_on=first_label_on,
        ready_on=ready_on,
        per_day=pending[-1][1] if pending else 0,
        next_training_at=training.next_training(now),
        zones={k: zones.get(k, 0) for k in ("healthy", "risk", "critical", "dead")},
        factors=[
            HealthFactorOut(factor=f, weight=round(w, 3))
            for f, w in sorted(model.weights.items(), key=lambda item: -abs(item[1]))
        ],
        versions=[HealthModelVersionOut.model_validate(v) for v in versions],
    )


@router.get("")
async def health_overview(owner: Owner, db: Db) -> HealthAdminOut:
    return await _overview(db)


@router.post("/train")
async def health_train_now(owner: Owner, db: Db) -> HealthAdminOut:
    """Train now (the minimums of data still apply: with too little, nothing changes)."""
    await training.train(db)
    await db.commit()
    return await _overview(db)


@router.get("/limits")
async def health_limits(owner: Owner, db: Db) -> ServiceLimitsOut | None:
    """The line before a block over every account of the service (ADR-064): only numbers, worked out with the health
    snapshots (every 3 hours, the last 30 days). Null until the first snapshot after the update."""
    stored = await service_lines(db)
    return ServiceLimitsOut.model_validate(stored) if stored else None
