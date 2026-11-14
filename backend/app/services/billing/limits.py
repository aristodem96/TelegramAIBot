"""Plan limits and the expired state, checked before something is created or started (ADR-026).

Over-limit use is never removed: only a *new* account / campaign / join / AI request is refused. Turned off with
`BILLING_ENFORCE=false` (local demos, most tests)."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Publication, User
from app.models.enums import LimitKind, PublicationStatus, Restriction
from app.services.billing import usage
from app.services.billing.subscription import Entitlement, get_entitlement
from app.services.errors import ServiceError
from app.services.settings import maintenance_on

SUBSCRIPTION_EXPIRED = "SUBSCRIPTION_EXPIRED"
PLAN_LIMIT = "PLAN_LIMIT"
FEATURE_RESTRICTED = "FEATURE_RESTRICTED"
MAINTENANCE = "MAINTENANCE"
ANALYTICS_LEVEL = "ANALYTICS_LEVEL"
MAINTENANCE_RECHECK = timedelta(minutes=5)

# The feature an admin can forbid that a limit kind belongs to.
LIMIT_FEATURE = {
    LimitKind.AI_GENERATIONS: Restriction.AI,
    LimitKind.ACCOUNTS: Restriction.NEW_ACCOUNTS,
    LimitKind.ACTIVE_CAMPAIGNS: Restriction.NEW_CAMPAIGNS,
}


class BillingLimitError(ServiceError):
    kind = "payment_required"


class FeatureRestricted(BillingLimitError):
    """An admin forbade this feature to the user (ADR-027)."""

    code = FEATURE_RESTRICTED
    kind = "forbidden"


class SubscriptionExpired(BillingLimitError):
    code = SUBSCRIPTION_EXPIRED


class PlanLimitError(BillingLimitError):
    code = PLAN_LIMIT


class AnalyticsLevelError(BillingLimitError):
    """The analytics level of the plan does not include this (ADR-028); `params`: `feature`, `needed`, `level`."""

    code = ANALYTICS_LEVEL


def enforced() -> bool:
    return get_settings().billing_enforce


def _now() -> datetime:
    return datetime.now(UTC)


async def check_feature(db: AsyncSession, user_id: int, feature: Restriction) -> None:
    """Refuse a feature an admin forbade to this user. Independent of `BILLING_ENFORCE`: it is the admin's decision."""
    forbidden = await db.scalar(select(User.restrictions).where(User.id == user_id))
    if forbidden and feature.value in forbidden:
        raise FeatureRestricted("This feature is turned off for your account", params={"feature": feature.value})


async def require_running(db: AsyncSession, user_id: int, now: datetime | None = None) -> Entitlement | None:
    """The user may start things (trial, paid or grace); `SubscriptionExpired` otherwise."""
    if not enforced():
        return None
    ent = await get_entitlement(db, user_id, now)
    if not ent.is_running:
        raise SubscriptionExpired("The subscription has ended", params={"active_until": str(ent.active_until)})
    return ent


async def _used(db: AsyncSession, user_id: int, kind: LimitKind, account_id: int | None, now: datetime | None) -> int:
    match kind:
        case LimitKind.ACCOUNTS:
            return await usage.count_accounts(db, user_id)
        case LimitKind.CHATS_PER_ACCOUNT:
            assert account_id is not None
            return await usage.chats_of_account(db, account_id)
        case LimitKind.PUBLICATIONS_PER_DAY:
            return await usage.count_publications(db, user_id, now)
        case LimitKind.AI_GENERATIONS:
            return await usage.count_ai_generations(db, user_id, now)
        case LimitKind.ACTIVE_CAMPAIGNS:
            return await usage.count_active_campaigns(db, user_id)
        case LimitKind.SEARCHES_PER_DAY:
            return await usage.count_searches(db, user_id, now)
        case LimitKind.DIRECT_PER_DAY:
            return await usage.count_direct(db, user_id, now, planned=True)


async def check_limit(
    db: AsyncSession,
    user_id: int,
    kind: LimitKind,
    *,
    add: int = 1,
    account_id: int | None = None,
    now: datetime | None = None,
) -> None:
    """Refuse when `add` more would pass the plan limit (or the subscription is over, or an admin forbade it)."""
    if kind in LIMIT_FEATURE:
        await check_feature(db, user_id, LIMIT_FEATURE[kind])
    ent = await require_running(db, user_id, now)
    if ent is None:
        return
    limit = ent.limit(kind)
    if limit is None:
        return
    used = await _used(db, user_id, kind, account_id, now)
    if used + add > limit:
        raise PlanLimitError(
            f"The plan limit is reached: {kind.value}",
            params={"kind": kind.value, "limit": limit, "used": used, "plan": ent.plan.code},
        )


# ---- sending (planner / publisher) ----


async def queued_publications(db: AsyncSession, user_id: int) -> int:
    """Planned sends that are not made yet: they will use the day's limit too."""
    return (
        await db.scalar(
            select(func.count())
            .select_from(Publication)
            .where(
                Publication.user_id == user_id,
                Publication.status.in_([PublicationStatus.PENDING, PublicationStatus.RETRY]),
            )
        )
        or 0
    )


@dataclass(frozen=True, slots=True)
class SendBudget:
    """How many more sends the planner may queue now for a user."""

    room: int | None  # None = unlimited
    blocked: str | None  # why `room` is 0: SUBSCRIPTION_EXPIRED / PLAN_LIMIT


async def send_budget(db: AsyncSession, user_id: int, now: datetime | None = None) -> SendBudget:
    """Daily publication limit minus what was sent in the last 24 h and what is already queued."""
    if not enforced():
        return SendBudget(None, None)
    ent = await get_entitlement(db, user_id, now)
    if not ent.is_running:
        return SendBudget(0, SUBSCRIPTION_EXPIRED)
    limit = ent.limit(LimitKind.PUBLICATIONS_PER_DAY)
    if limit is None:
        return SendBudget(None, None)
    room = limit - await usage.count_publications(db, user_id, now) - await queued_publications(db, user_id)
    return SendBudget(max(room, 0), PLAN_LIMIT if room <= 0 else None)


@dataclass(frozen=True, slots=True)
class SendGate:
    code: str
    retry_at: datetime | None  # None = do not send at all (the subscription is over)


async def send_gate(db: AsyncSession, user_id: int, now: datetime | None = None) -> SendGate | None:
    """The last check before a send: `None` = go on. The daily limit delays the send until the oldest send of the
    window ages out; an ended subscription skips it."""
    now = now or _now()
    if await maintenance_on(db):  # the owner paused all sends (ADR-027): look again in a few minutes
        return SendGate(MAINTENANCE, now + MAINTENANCE_RECHECK)
    if not enforced():
        return None
    ent = await get_entitlement(db, user_id, now)
    if not ent.is_running:
        return SendGate(SUBSCRIPTION_EXPIRED, None)
    limit = ent.limit(LimitKind.PUBLICATIONS_PER_DAY)
    if limit is None or await usage.count_publications(db, user_id, now) < limit:
        return None
    edge = await db.scalar(
        select(Publication.sent_at)
        .where(
            Publication.user_id == user_id,
            Publication.status == PublicationStatus.SENT,
            Publication.sent_at >= now - usage.PUBLICATIONS_WINDOW,
        )
        .order_by(Publication.sent_at.desc())
        .offset(max(limit - 1, 0))
        .limit(1)
    )
    return SendGate(PLAN_LIMIT, (edge or now) + usage.PUBLICATIONS_WINDOW)


# ---- analytics levels of the plan (ADR-028) ----

ANALYTICS_LEVELS = ("basic", "full", "full_export")
ANALYTICS_BASIC_DAYS = 30  # the longest period the basic level may look at
# The cheapest plan that has a level, for the "available in the Pro plan" hint.
ANALYTICS_PLAN = {"basic": "start", "full": "pro", "full_export": "business"}


def _rank(level: str) -> int:
    return ANALYTICS_LEVELS.index(level) if level in ANALYTICS_LEVELS else 0


async def analytics_level(db: AsyncSession, user_id: int) -> str:
    """What the user's plan includes: `basic`, `full` or `full_export`. Everything when billing is not enforced.
    An ended subscription keeps its level: the history stays readable."""
    if not enforced():
        return "full_export"
    return (await get_entitlement(db, user_id)).plan.analytics


async def require_analytics(db: AsyncSession, user_id: int, needed: str, feature: str, **params: object) -> None:
    """Refuse a feature above the plan's analytics level (`feature`: details / period / export)."""
    level = await analytics_level(db, user_id)
    if _rank(level) < _rank(needed):
        raise AnalyticsLevelError(
            "The analytics level of your plan does not include this",
            params={"feature": feature, "needed": needed, "plan": ANALYTICS_PLAN[needed], "level": level, **params},
        )
