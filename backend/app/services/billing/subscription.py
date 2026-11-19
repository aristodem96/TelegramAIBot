"""Subscription state and rights of a user (ADR-026)."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Plan, Subscription, User
from app.models.enums import LimitKind, SubscriptionState
from app.services.billing.plans import TRIAL_PLAN_CODE, Term, base_term, ensure_default_plans, get_plan


class BillingError(Exception):
    pass


def _now() -> datetime:
    return datetime.now(UTC)


def state_of(sub: Subscription, now: datetime, grace_days: int) -> SubscriptionState:
    if now < sub.active_until:
        return SubscriptionState.TRIAL if sub.is_trial else SubscriptionState.ACTIVE
    if now < sub.active_until + timedelta(days=grace_days):
        return SubscriptionState.GRACE
    return SubscriptionState.EXPIRED


@dataclass(frozen=True)
class Entitlement:
    """What the user may do right now: the plan whose limits apply and the state of the subscription."""

    plan: Plan
    state: SubscriptionState
    started_at: datetime | None
    active_until: datetime | None
    grace_until: datetime | None
    overrides: dict[str, int | None] = field(default_factory=dict)  # the user's own limits (ADR-027)

    @property
    def is_running(self) -> bool:
        """Sending, running campaigns and creating things are allowed (trial, paid or grace)."""
        return self.state != SubscriptionState.EXPIRED

    def limit(self, kind: LimitKind) -> int | None:
        """The limit that applies: the user's own (set by an admin) or the plan's; `None` = unlimited."""
        if kind.value in self.overrides:
            return self.overrides[kind.value]
        return {
            LimitKind.ACCOUNTS: self.plan.max_accounts,
            LimitKind.CHATS_PER_ACCOUNT: self.plan.max_chats_per_account,
            LimitKind.PUBLICATIONS_PER_DAY: self.plan.max_publications_per_day,
            LimitKind.AI_GENERATIONS: self.plan.max_ai_generations,
            LimitKind.ACTIVE_CAMPAIGNS: self.plan.max_active_campaigns,
            LimitKind.SEARCHES_PER_DAY: self.plan.max_searches_per_day,
            LimitKind.DIRECT_PER_DAY: self.plan.max_direct_per_day,
        }[kind]

    @property
    def search_results(self) -> int | None:
        """Groups one topic search shows at most (ADR-042); `None` = unlimited."""
        return self.plan.max_search_results


async def _overrides(db: AsyncSession, user_id: int) -> dict[str, int | None]:
    value = await db.scalar(select(User.limit_overrides).where(User.id == user_id))
    return dict(value) if value else {}


async def get_entitlement(db: AsyncSession, user_id: int, now: datetime | None = None) -> Entitlement:
    """The user's subscription state. A user without a subscription (never got a trial) counts as expired with the
    limits of the trial plan, so nothing runs until a plan is granted or paid."""
    now = now or _now()
    sub = await db.scalar(select(Subscription).where(Subscription.user_id == user_id))
    if sub is None:
        await ensure_default_plans(db)
        plan = await get_plan(db, TRIAL_PLAN_CODE)
        assert plan is not None
        return Entitlement(plan, SubscriptionState.EXPIRED, None, None, None, await _overrides(db, user_id))
    plan = await db.get(Plan, sub.plan_id)
    assert plan is not None
    grace = timedelta(days=get_settings().billing_grace_days)
    return Entitlement(
        plan=plan,
        state=state_of(sub, now, get_settings().billing_grace_days),
        started_at=sub.started_at,
        active_until=sub.active_until,
        grace_until=sub.active_until + grace,
        overrides=await _overrides(db, user_id),
    )


async def grant_trial(db: AsyncSession, user_id: int, now: datetime | None = None) -> Subscription | None:
    """The one-time trial (Pro limits, ADR-058). Does nothing when the user already has a subscription row, so the trial
    cannot be repeated."""
    if await db.scalar(select(Subscription.id).where(Subscription.user_id == user_id)):
        return None
    days = get_settings().billing_trial_days
    if days <= 0:
        return None
    await ensure_default_plans(db)
    plan = await get_plan(db, TRIAL_PLAN_CODE)
    assert plan is not None
    now = now or _now()
    sub = Subscription(
        user_id=user_id, plan_id=plan.id, started_at=now, active_until=now + timedelta(days=days), is_trial=True
    )
    db.add(sub)
    await db.flush()
    return sub


async def grant_plan(
    db: AsyncSession, user_id: int, plan_code: str, days: int, now: datetime | None = None
) -> Subscription:
    """Give a plan manually (CLI now, admin panel in Phase 7): the same plan is extended, another one starts now."""
    plan = await get_plan(db, plan_code)
    if plan is None:
        raise BillingError(f"Unknown plan: {plan_code}")
    now = now or _now()
    sub = await db.scalar(select(Subscription).where(Subscription.user_id == user_id).with_for_update())
    if sub is None:
        sub = Subscription(user_id=user_id, plan_id=plan.id, started_at=now, active_until=now + timedelta(days=days))
        db.add(sub)
    elif sub.plan_id == plan.id and not sub.is_trial:
        sub.active_until = max(sub.active_until, now) + timedelta(days=days)
    else:
        sub.plan_id, sub.is_trial = plan.id, False
        sub.started_at, sub.active_until = now, now + timedelta(days=days)
        sub.day_value_usdt = None  # a granted plan: its rest is worth the plan's base price
    await db.flush()
    return sub


def _day_value(sub: Subscription, plan: Plan) -> float:
    """What a day left of `sub` is worth, USDT: what was paid for it, or the plan's base price per day."""
    if sub.day_value_usdt is not None:
        return float(sub.day_value_usdt)
    return float(plan.price_usdt) / plan.period_days


def apply_payment(
    sub: Subscription | None, old_plan: Plan | None, plan: Plan, now: datetime, term: Term | None = None
) -> tuple[datetime, float]:
    """The subscription end after paying `plan` for `term` (its base period when None), and the days added on top
    (ADR-026, ADR-058).

    The same running paid plan is extended from its end. Another running paid plan starts now and the unused rest of the
    old one is converted by price — a day of it is worth what was paid for it — into days of the new one at the price of
    the bought term. A trial, an ended subscription or none start now."""
    term = term or base_term(plan)
    period = float(term.days)
    if sub is None or old_plan is None or sub.is_trial or sub.active_until <= now:
        return now + timedelta(days=period), 0.0
    if sub.plan_id == plan.id:
        return sub.active_until + timedelta(days=period), 0.0
    left_days = (sub.active_until - now).total_seconds() / 86400
    extra = left_days * _day_value(sub, old_plan) / term.day_value
    return now + timedelta(days=period + extra), round(extra, 2)


def paid_day_value(sub: Subscription | None, plan: Plan, term: Term, now: datetime) -> float:
    """A day's worth after paying `plan` for `term`: the term's own price per day, or — when the same running paid plan
    is extended — the average over what was left and the new term."""
    if sub is None or sub.is_trial or sub.active_until <= now or sub.plan_id != plan.id:
        return term.day_value
    left = (sub.active_until - now).total_seconds() / 86400
    return (left * _day_value(sub, plan) + float(term.price_usdt)) / (left + term.days)
