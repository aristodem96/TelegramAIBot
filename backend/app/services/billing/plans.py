"""Tariffs (docs/modules/billing.md). The table `plans` is the source of truth; these values only fill it."""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Plan

TRIAL_PLAN_CODE = "start"  # the trial has the limits of this plan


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


# Draft numbers, to be confirmed by the owner (ADR-012).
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
        "basic",
        1,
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
        "full",
        2,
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
            db.add(
                Plan(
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
            )
    await db.flush()


async def list_plans(db: AsyncSession, *, only_active: bool = True) -> list[Plan]:
    query = select(Plan).order_by(Plan.sort_order, Plan.id)
    if only_active:
        query = query.where(Plan.is_active)
    return list(await db.scalars(query))


async def get_plan(db: AsyncSession, code: str) -> Plan | None:
    return await db.scalar(select(Plan).where(Plan.code == code))
