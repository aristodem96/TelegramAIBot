"""Response builders shared by the user's billing API and the admin area."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Payment, Plan
from app.models.enums import LimitKind
from app.schemas.billing import LimitUsageOut, PaymentOut, PayMethodOut, PlanOut, SubscriptionOut
from app.services.billing.limits import enforced
from app.services.billing.payments import payou_methods_for, plan_price
from app.services.billing.subscription import get_entitlement
from app.services.billing.usage import get_usage


async def subscription_out(db: AsyncSession, user_id: int) -> SubscriptionOut:
    """Plan, state and the usage of every limit (the user's own limits, if an admin set them, count)."""
    ent = await get_entitlement(db, user_id)
    usage = await get_usage(db, user_id)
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
        analytics_level=ent.plan.analytics if enforced() else "full_export",  # type: ignore[arg-type]
        catalog=ent.plan.catalog if enforced() else True,
    )


def plan_out(plan: Plan) -> PlanOut:
    """A plan with the ways to pay it by card that are offered now."""
    methods = [
        PayMethodOut(code=m.code, currency=m.currency, amount=float(plan_price(plan, m.currency) or 0))
        for m in payou_methods_for(plan)
    ]
    return PlanOut.model_validate(plan).model_copy(update={"card_methods": methods})


async def payment_out(db: AsyncSession, payment: Payment) -> PaymentOut:
    plan = await db.get(Plan, payment.plan_id)
    assert plan is not None
    return PaymentOut(
        id=payment.id,
        plan_code=plan.code,
        plan_name=plan.name,
        amount=float(payment.amount),
        currency=payment.currency,
        provider=payment.provider,
        method=payment.method,
        status=payment.status,
        pay_url=payment.pay_url,
        expires_at=payment.expires_at,
        paid_at=payment.paid_at,
        applied_until=payment.applied_until,
        credited_days=float(payment.credited_days) if payment.credited_days is not None else None,
        created_at=payment.created_at,
    )
