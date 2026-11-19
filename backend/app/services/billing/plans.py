"""Tariffs (docs/modules/billing.md). The table `plans` is the source of truth; these values only fill it."""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Plan, PlanTerm

TRIAL_PLAN_CODE = "pro"  # the trial has the limits of this plan (ADR-058; was Start)


@dataclass(frozen=True)
class PlanSeed:
    code: str
    name: str
    price_usdt: str
    max_accounts: int | None
    max_chats_per_account: int | None
    max_publications_per_day: int | None
    max_ai_generations: int | None
    max_active_campaigns: int | None
    analytics: str
    sort_order: int
    catalog: bool = False  # the catalog of groups and folders (ADR-031)
    max_searches_per_day: int | None = None  # topic group search (ADR-042)
    max_direct_per_day: int | None = None  # private messages a day (ADR-044)
    max_search_results: int | None = None
    terms: tuple[tuple[int, str], ...] = ()  # other terms (days, USD) besides the 30 days (ADR-058)


# The owner's numbers (ADR-012, ADR-058): all features in every plan, plans differ by accounts and volumes.
DEFAULT_PLANS = (
    PlanSeed(
        "start",
        "Start",
        "15.00",
        3,
        50,
        300,
        100,
        3,
        "full_export",
        1,
        catalog=True,
        terms=((365, "120.00"),),
        max_searches_per_day=5,
        max_search_results=30,
        max_direct_per_day=30,
    ),
    PlanSeed(
        "pro",
        "Pro",
        "39.00",
        15,
        200,
        2_000,
        1_000,
        20,
        "full_export",
        2,
        catalog=True,
        terms=((7, "15.00"), (365, "290.00")),
        max_searches_per_day=20,
        max_search_results=100,
        max_direct_per_day=150,
    ),
    PlanSeed(
        "business",
        "Business",
        "99.00",
        50,
        500,
        10_000,
        5_000,
        None,
        "full_export",
        3,
        catalog=True,
        terms=((7, "35.00"), (365, "690.00")),
        max_searches_per_day=None,
        max_search_results=300,
        max_direct_per_day=500,
    ),
)


async def ensure_default_plans(db: AsyncSession) -> None:
    """Insert the plans that are missing (by code); existing rows are never touched, so edited prices stay."""
    have = set(await db.scalars(select(Plan.code)))
    for seed in DEFAULT_PLANS:
        if seed.code not in have:
            plan = Plan(
                code=seed.code,
                name=seed.name,
                price_usdt=Decimal(seed.price_usdt),
                period_days=30,
                max_accounts=seed.max_accounts,
                max_chats_per_account=seed.max_chats_per_account,
                max_publications_per_day=seed.max_publications_per_day,
                max_ai_generations=seed.max_ai_generations,
                max_active_campaigns=seed.max_active_campaigns,
                analytics=seed.analytics,
                catalog=seed.catalog,
                max_searches_per_day=seed.max_searches_per_day,
                max_direct_per_day=seed.max_direct_per_day,
                max_search_results=seed.max_search_results,
                sort_order=seed.sort_order,
            )
            db.add(plan)
            await db.flush()
            for days, price in seed.terms:
                db.add(PlanTerm(plan_id=plan.id, days=days, price_usdt=Decimal(price)))
    await db.flush()


async def list_plans(db: AsyncSession, *, only_active: bool = True) -> list[Plan]:
    query = select(Plan).order_by(Plan.sort_order, Plan.id)
    if only_active:
        query = query.where(Plan.is_active)
    return list(await db.scalars(query))


async def get_plan(db: AsyncSession, code: str) -> Plan | None:
    return await db.scalar(select(Plan).where(Plan.code == code))


@dataclass(frozen=True)
class Term:
    """A term a plan is sold for (ADR-058): the base period from `Plan` or a row of `plan_terms`."""

    days: int
    price_usdt: Decimal
    price_uah: Decimal | None
    price_rub: Decimal | None

    @property
    def day_value(self) -> float:
        return float(self.price_usdt) / self.days


def base_term(plan: Plan) -> Term:
    return Term(plan.period_days, plan.price_usdt, plan.price_uah, plan.price_rub)


async def plan_terms(db: AsyncSession, plan: Plan) -> list[Term]:
    """Every term the plan is sold for, the shortest first; the base period is always there."""
    rows = await db.scalars(select(PlanTerm).where(PlanTerm.plan_id == plan.id))
    terms = {t.days: Term(t.days, t.price_usdt, t.price_uah, t.price_rub) for t in rows}
    terms[plan.period_days] = base_term(plan)
    return [terms[d] for d in sorted(terms)]


async def get_term(db: AsyncSession, plan: Plan, days: int | None) -> Term | None:
    """The term of `days` (None = the base period), or None when the plan is not sold for it."""
    if days is None or days == plan.period_days:
        return base_term(plan)
    return next((t for t in await plan_terms(db, plan) if t.days == days), None)
