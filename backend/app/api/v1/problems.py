from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.api.deps import CurrentUser, Db
from app.api.naming import account_name
from app.models import Campaign, Chat, Problem, TgAccount
from app.models.enums import ProblemSeverity
from app.schemas.problems import ProblemOut, ProblemSummaryOut
from app.services.analytics.problems import SEVERITY_ORDER

router = APIRouter(prefix="/problems", tags=["problems"])


@router.get("")
async def list_problems(
    user: CurrentUser, db: Db, severity: Annotated[list[ProblemSeverity] | None, Query()] = None
) -> list[ProblemOut]:
    """Open problems, the most critical first (then the newest). They close by themselves when the cause is gone."""
    where = [Problem.user_id == user.id, Problem.resolved_at.is_(None)]
    if severity:
        where.append(Problem.severity.in_(severity))
    problems = list(
        await db.scalars(select(Problem).where(*where).order_by(Problem.opened_at.desc(), Problem.id.desc()))
    )
    problems.sort(key=lambda p: SEVERITY_ORDER[p.severity])  # stable: the newest stays first inside a severity

    async def names(model, ids: set[int | None]):
        ids.discard(None)
        return {o.id: o for o in await db.scalars(select(model).where(model.id.in_(ids)))} if ids else {}

    accounts = await names(TgAccount, {p.account_id for p in problems})
    chats = await names(Chat, {p.chat_id for p in problems})
    campaigns = await names(Campaign, {p.campaign_id for p in problems})
    return [
        ProblemOut(
            id=p.id,
            type=p.type,
            severity=p.severity,
            account_id=p.account_id,
            account_name=account_name(accounts[p.account_id]) if p.account_id in accounts else None,
            chat_id=p.chat_id,
            chat_title=chats[p.chat_id].title if p.chat_id in chats else None,
            campaign_id=p.campaign_id,
            campaign_name=campaigns[p.campaign_id].name if p.campaign_id in campaigns else None,
            details=p.details,
            opened_at=p.opened_at,
        )  # fmt: skip
        for p in problems
    ]


@router.get("/summary")
async def problems_summary(user: CurrentUser, db: Db) -> ProblemSummaryOut:
    """Counts of open problems by severity (the badge in the menu)."""
    rows = dict(
        (
            await db.execute(
                select(Problem.severity, func.count())
                .where(Problem.user_id == user.id, Problem.resolved_at.is_(None))
                .group_by(Problem.severity)
            )
        ).all()
    )
    c, s, w = (rows.get(x, 0) for x in (ProblemSeverity.CRITICAL, ProblemSeverity.SERIOUS, ProblemSeverity.WARNING))
    return ProblemSummaryOut(critical=c, serious=s, warning=w, total=c + s + w)
