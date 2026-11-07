from fastapi import APIRouter

from app.api.deps import CurrentUser, Db
from app.models.enums import LimitKind
from app.schemas.billing import LimitUsageOut, PlanOut, SubscriptionOut
from app.services.billing.plans import list_plans
from app.services.billing.subscription import get_entitlement
from app.services.billing.usage import get_usage

router = APIRouter(prefix="/billing", tags=["billing"])


@router.get("/plans")
async def plans(user: CurrentUser, db: Db) -> list[PlanOut]:
    """Tariffs the user can choose from, the cheapest first."""
    return [PlanOut.model_validate(p) for p in await list_plans(db)]


@router.get("/subscription")
async def subscription(user: CurrentUser, db: Db) -> SubscriptionOut:
    """Current plan and state (trial / active / grace / expired) with the usage of every limit."""
    ent = await get_entitlement(db, user.id)
    usage = await get_usage(db, user.id)
    limits = []
    for kind in LimitKind:
        limit, used = ent.limit(kind), usage[kind]
        limits.append(LimitUsageOut(kind=kind, limit=limit, used=used, over=limit is not None and used > limit))
    return SubscriptionOut(
        plan=PlanOut.model_validate(ent.plan),
        state=ent.state,
        started_at=ent.started_at,
        active_until=ent.active_until,
        grace_until=ent.grace_until,
        limits=limits,
    )
