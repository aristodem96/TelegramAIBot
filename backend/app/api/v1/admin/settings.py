from decimal import Decimal

from fastapi import APIRouter, Request
from sqlalchemy import delete, func, select

from app.api.deps import Admin, Db, Owner, client_ip
from app.api.errors import ApiError, NotFound
from app.models import Plan, PlanTerm, Subscription
from app.schemas.admin import (
    AccountLimits,
    AccountLimitsOut,
    AdminPlanOut,
    AnnouncementIn,
    AnnouncementOut,
    LocalizedText,
    MaintenanceIn,
    MaintenanceOut,
    PlanTermIn,
    PlanUpdate,
    SettingsOut,
)
from app.services.billing.plans import plan_terms
from app.services.events import audit
from app.services.settings import (
    ACCOUNT_LIMITS,
    ANNOUNCEMENT,
    MAINTENANCE,
    account_limits,
    default_limits,
    get_setting,
    set_setting,
)

router = APIRouter(tags=["admin"])

MONEY_FIELDS = ("price_usdt", "price_uah", "price_rub")


def _float(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


NOT_CLEARABLE = ("name", "price_usdt", "period_days", "analytics", "catalog", "sort_order", "is_active")
LIMIT_FIELDS = (
    "max_accounts",
    "max_chats_per_account",
    "max_publications_per_day",
    "max_ai_generations",
    "max_active_campaigns",
    "max_searches_per_day",
    "max_search_results",
    "max_direct_per_day",
)


async def load_settings(db) -> SettingsOut:
    announcement = await get_setting(db, ANNOUNCEMENT) or {}
    maintenance = await get_setting(db, MAINTENANCE) or {}
    return SettingsOut(
        announcement=AnnouncementOut(
            enabled=bool(announcement.get("enabled")),
            level=announcement.get("level", "info"),
            text=LocalizedText(**(announcement.get("text") or {})),
        ),
        maintenance=MaintenanceOut(
            enabled=bool(maintenance.get("enabled")), text=LocalizedText(**(maintenance.get("text") or {}))
        ),
        limits=AccountLimitsOut(
            values=await account_limits(db),
            defaults=default_limits(),
            overridden=sorted((await get_setting(db, ACCOUNT_LIMITS) or {}).keys()),
        ),
    )


@router.get("/settings")
async def get_settings_view(admin: Admin, db: Db) -> SettingsOut:
    """The announcement and the maintenance mode as they are now (admins read, the owner changes)."""
    return await load_settings(db)


@router.put("/settings/announcement")
async def set_announcement(body: AnnouncementIn, owner: Owner, db: Db, request: Request) -> SettingsOut:
    """A notice every user sees at the top of the panel. Owner only; 422 `ANNOUNCEMENT_EMPTY` if on without text."""
    if body.enabled and not body.text.filled():
        raise ApiError(422, "ANNOUNCEMENT_EMPTY", "Write the text of the announcement")
    old = await get_setting(db, ANNOUNCEMENT)
    await set_setting(db, ANNOUNCEMENT, body.model_dump(), owner.id)
    audit(db, owner.id, "admin.settings.announcement", "setting", None, ip=client_ip(request),
          enabled=body.enabled, level=body.level, was_enabled=bool(old and old.get("enabled")))  # fmt: skip
    await db.commit()
    return await load_settings(db)


@router.put("/settings/maintenance")
async def set_maintenance(body: MaintenanceIn, owner: Owner, db: Db, request: Request) -> SettingsOut:
    """Pause all sending (planned sends wait, nothing new is planned, accounts do not talk to each other). The panel
    keeps working. Runs missed meanwhile are not made up. Owner only."""
    old = await get_setting(db, MAINTENANCE)
    await set_setting(db, MAINTENANCE, body.model_dump(), owner.id)
    audit(db, owner.id, "admin.settings.maintenance", "setting", None, ip=client_ip(request),
          enabled=body.enabled, was_enabled=bool(old and old.get("enabled")))  # fmt: skip
    await db.commit()
    return await load_settings(db)


@router.put("/settings/limits")
async def set_account_limits(body: AccountLimits, owner: Owner, db: Db, request: Request) -> SettingsOut:
    """Per-account limits of interaction and auto-replies; they apply from the next step, no restart. Only the sent
    fields change; `null` returns a field to the server default. Owner only."""
    stored = dict(await get_setting(db, ACCOUNT_LIMITS) or {})
    before = await account_limits(db)
    for field in body.model_fields_set:
        value = getattr(body, field)
        if value is None:
            stored.pop(field, None)
        else:
            stored[field] = value
    await set_setting(db, ACCOUNT_LIMITS, stored, owner.id)
    after = await account_limits(db)
    changes = {k: [before[k], after[k]] for k in after if before[k] != after[k]}
    audit(db, owner.id, "admin.settings.limits", "setting", None, ip=client_ip(request), changes=changes)
    await db.commit()
    return await load_settings(db)


# ---- plans ----


async def _plans(db) -> list[AdminPlanOut]:
    counts = dict((await db.execute(select(Subscription.plan_id, func.count()).group_by(Subscription.plan_id))).all())
    plans = list(await db.scalars(select(Plan).order_by(Plan.sort_order, Plan.id)))
    return [
        AdminPlanOut(
            code=p.code,
            name=p.name,
            price_usdt=float(p.price_usdt),
            price_uah=float(p.price_uah) if p.price_uah is not None else None,
            price_rub=float(p.price_rub) if p.price_rub is not None else None,
            period_days=p.period_days,
            max_accounts=p.max_accounts,
            max_chats_per_account=p.max_chats_per_account,
            max_publications_per_day=p.max_publications_per_day,
            max_ai_generations=p.max_ai_generations,
            max_active_campaigns=p.max_active_campaigns,
            max_searches_per_day=p.max_searches_per_day,
            max_search_results=p.max_search_results,
            max_direct_per_day=p.max_direct_per_day,
            analytics=p.analytics,  # type: ignore[arg-type]
            catalog=p.catalog,
            sort_order=p.sort_order,
            is_active=p.is_active,
            users=int(counts.get(p.id, 0)),
            terms=[
                PlanTermIn(
                    days=t.days,
                    price_usdt=float(t.price_usdt),
                    price_uah=float(t.price_uah) if t.price_uah is not None else None,
                    price_rub=float(t.price_rub) if t.price_rub is not None else None,
                )
                for t in await plan_terms(db, p)
                if t.days != p.period_days
            ],
        )  # fmt: skip
        for p in plans
    ]


@router.get("/plans")
async def list_plans(admin: Admin, db: Db) -> list[AdminPlanOut]:
    """Every plan, hidden ones too, with the number of users on it."""
    return await _plans(db)


@router.put("/plans/{code}")
async def update_plan(code: str, body: PlanUpdate, owner: Owner, db: Db, request: Request) -> list[AdminPlanOut]:
    """Change prices and limits (owner only). Limits apply to current users at once; an invoice already made keeps its
    price. Send `null` for a limit to make it unlimited; fields left out do not change."""
    plan = await db.scalar(select(Plan).where(Plan.code == code))
    if plan is None:
        raise NotFound("Plan")
    sent = body.model_fields_set
    old: dict[str, object] = {}
    new: dict[str, object] = {}
    if "terms" in sent and body.terms is not None:
        old_terms = {
            t.days: [float(t.price_usdt), _float(t.price_uah), _float(t.price_rub)]
            for t in await db.scalars(select(PlanTerm).where(PlanTerm.plan_id == plan.id))
        }
        await db.execute(delete(PlanTerm).where(PlanTerm.plan_id == plan.id))
        new_terms: dict[int, list[float | None]] = {}
        for term in body.terms:
            if term.days == plan.period_days or term.days in new_terms:
                continue  # the base period is the plan's own price; a repeated term is taken once
            db.add(
                PlanTerm(
                    plan_id=plan.id,
                    days=term.days,
                    price_usdt=Decimal(str(term.price_usdt)),
                    price_uah=Decimal(str(term.price_uah)) if term.price_uah is not None else None,
                    price_rub=Decimal(str(term.price_rub)) if term.price_rub is not None else None,
                )
            )
            new_terms[term.days] = [term.price_usdt, term.price_uah, term.price_rub]
        if old_terms != new_terms:
            old["terms"], new["terms"] = old_terms, new_terms
    for field in sent - {"terms"}:
        value = getattr(body, field)
        if (
            field in ("name", "price_usdt", "period_days", "analytics", "catalog", "sort_order", "is_active")
            and value is None
        ):
            continue  # these cannot be cleared
        current = getattr(plan, field)
        money = field in MONEY_FIELDS
        value = Decimal(str(value)) if money and value is not None else value
        if current != value:
            old[field], new[field] = (
                (float(current) if money and current is not None else current),
                (float(value) if money and value is not None else value),
            )
            setattr(plan, field, value)
    if new:
        audit(db, owner.id, "admin.plan.update", "plan", plan.id, ip=client_ip(request), code=code, old=old, new=new)
    await db.commit()
    return await _plans(db)
