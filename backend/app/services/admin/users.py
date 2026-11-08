"""What an admin does to a user (docs/modules/admin.md, ADR-027). Every action is written to the audit log with the
admin as the actor; the caller commits."""

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import get_settings
from app.core.security import hash_password
from app.models import Campaign, InteractionGroup, Plan, Publication, Subscription, TgAccount, User
from app.models.enums import (
    CampaignStatus,
    InteractionGroupStatus,
    LimitKind,
    Restriction,
    SubscriptionState,
    UserRole,
    UserStatus,
)
from app.services.auth import revoke_all
from app.services.billing.subscription import BillingError, grant_plan
from app.services.errors import ServiceError
from app.services.events import audit
from app.services.interaction.scheduler import pause_group
from app.services.posting.campaigns import pause_campaign, stop_campaign


class AdminError(ServiceError):
    code = "ADMIN_ERROR"


def _forbidden(message: str, code: str) -> AdminError:
    return AdminError(message, code=code, kind="forbidden")


def ensure_can_manage(actor: User, target: User, *, self_ok: bool = False) -> None:
    """Admins manage ordinary users; other admins and owners only an owner can touch (docs/modules/admin.md)."""
    if target.id == actor.id and not self_ok:
        raise _forbidden("You cannot do this to yourself", "CANNOT_CHANGE_SELF")
    if target.role != UserRole.USER and actor.role != UserRole.OWNER:
        raise _forbidden("Only an owner manages admins and owners", "CANNOT_MANAGE_ADMIN")


def _now() -> datetime:
    return datetime.now(UTC)


# ---- list ----


def state_filter(state: SubscriptionState, now: datetime) -> ColumnElement[bool]:
    """The subscription state as an SQL condition (as `state_of`; no subscription counts as expired)."""
    grace = timedelta(days=get_settings().billing_grace_days)
    ended = Subscription.active_until <= now
    match state:
        case SubscriptionState.TRIAL:
            return and_(Subscription.active_until > now, Subscription.is_trial)
        case SubscriptionState.ACTIVE:
            return and_(Subscription.active_until > now, Subscription.is_trial.is_(False))
        case SubscriptionState.GRACE:
            return and_(ended, Subscription.active_until + grace > now)
        case SubscriptionState.EXPIRED:
            return or_(Subscription.id.is_(None), Subscription.active_until + grace <= now)


def user_filters(
    *,
    q: str | None = None,
    role: UserRole | None = None,
    status: UserStatus | None = None,
    plan: str | None = None,
    state: SubscriptionState | None = None,
    registered_from: datetime | None = None,
    registered_to: datetime | None = None,
    active_days: int | None = None,
    min_accounts: int | None = None,
    now: datetime | None = None,
) -> list[ColumnElement[bool]]:
    """Conditions for the user list; the query must join `Subscription` and `Plan` (outer)."""
    now = now or _now()
    where: list[ColumnElement[bool]] = []
    if q and q.strip():
        text = q.strip()
        like = f"%{text.replace('%', r'\%').replace('_', r'\_')}%"
        conditions = [User.email.ilike(like), User.username.ilike(like)]
        if text.isdigit():
            conditions += [User.id == int(text), User.tg_user_id == int(text)]
        where.append(or_(*conditions))
    if role:
        where.append(User.role == role)
    if status:
        where.append(User.status == status)
    if plan:
        where.append(Plan.code == plan)
    if state:
        where.append(state_filter(state, now))
    if registered_from:
        where.append(User.created_at >= registered_from)
    if registered_to:
        where.append(User.created_at < registered_to)
    if active_days:
        since = now - timedelta(days=active_days)
        where.append(exists().where(Publication.user_id == User.id, Publication.scheduled_at >= since))
    if min_accounts:
        accounts = select(func.count()).select_from(TgAccount).where(TgAccount.user_id == User.id).scalar_subquery()
        where.append(accounts >= min_accounts)
    return where


# ---- actions ----


async def block_user(db: AsyncSession, actor: User, target: User, reason: str, ip: str | None = None) -> None:
    """Forbid login, end the panel sessions, pause everything that runs on its own."""
    ensure_can_manage(actor, target)
    target.status = UserStatus.BLOCKED
    target.blocked_reason = reason
    await revoke_all(db, target.id)
    paused = await _pause_everything(db, target.id)
    audit(db, actor.id, "admin.user.block", "user", target.id, ip=ip, reason=reason, **paused)


async def _pause_everything(db: AsyncSession, user_id: int) -> dict[str, int]:
    campaigns = list(
        await db.scalars(select(Campaign).where(Campaign.user_id == user_id, Campaign.status == CampaignStatus.ACTIVE))
    )
    for campaign in campaigns:
        await pause_campaign(db, campaign)
    groups = list(
        await db.scalars(
            select(InteractionGroup).where(
                InteractionGroup.user_id == user_id, InteractionGroup.status == InteractionGroupStatus.ACTIVE
            )
        )
    )
    for group in groups:
        await pause_group(db, group)
    return {"campaigns_paused": len(campaigns), "groups_paused": len(groups)}


async def unblock_user(db: AsyncSession, actor: User, target: User, ip: str | None = None) -> None:
    """Let the user in again. Campaigns stay paused: the user starts them when ready."""
    ensure_can_manage(actor, target)
    target.status = UserStatus.ACTIVE
    target.blocked_reason = None
    audit(db, actor.id, "admin.user.unblock", "user", target.id, ip=ip)


async def set_restrictions(
    db: AsyncSession,
    actor: User,
    target: User,
    limit_overrides: dict[LimitKind, int | None],
    restrictions: list[Restriction],
    ip: str | None = None,
) -> None:
    """Replace the user's own limits and forbidden features (ADR-027). An empty set removes them."""
    ensure_can_manage(actor, target)
    old: dict[str, Any] = {"limit_overrides": target.limit_overrides, "restrictions": target.restrictions}
    target.limit_overrides = {kind.value: value for kind, value in limit_overrides.items()} or None
    target.restrictions = sorted({r.value for r in restrictions}) or None
    audit(
        db, actor.id, "admin.user.restrict", "user", target.id, ip=ip, old=old,
        new={"limit_overrides": target.limit_overrides, "restrictions": target.restrictions},
    )  # fmt: skip


async def grant_subscription(
    db: AsyncSession, actor: User, target: User, plan_code: str, days: int, ip: str | None = None
) -> Subscription:
    """Give or extend a plan by hand (the same plan is extended, another one starts now)."""
    ensure_can_manage(actor, target, self_ok=True)
    try:
        sub = await grant_plan(db, target.id, plan_code, days)
    except BillingError as exc:
        raise AdminError(str(exc), code="PLAN_NOT_FOUND", kind="invalid", params={"plan": plan_code}) from exc
    audit(db, actor.id, "admin.user.grant", "user", target.id, ip=ip, plan=plan_code, days=days,
          until=sub.active_until.isoformat())  # fmt: skip
    return sub


async def stop_campaigns(db: AsyncSession, actor: User, target: User, ip: str | None = None) -> int:
    """Finish every running or paused campaign of the user."""
    ensure_can_manage(actor, target, self_ok=True)
    campaigns = list(
        await db.scalars(
            select(Campaign).where(
                Campaign.user_id == target.id, Campaign.status.in_([CampaignStatus.ACTIVE, CampaignStatus.PAUSED])
            )
        )
    )
    for campaign in campaigns:
        await stop_campaign(db, campaign)
    audit(db, actor.id, "admin.user.stop_campaigns", "user", target.id, ip=ip, count=len(campaigns))
    return len(campaigns)


async def set_role(db: AsyncSession, actor: User, target: User, role: UserRole, ip: str | None = None) -> None:
    """Only an owner changes roles, never their own."""
    if actor.role != UserRole.OWNER:
        raise _forbidden("Only an owner changes roles", "OWNER_ONLY")
    if target.id == actor.id:
        raise _forbidden("You cannot do this to yourself", "CANNOT_CHANGE_SELF")
    old = target.role
    target.role = role
    audit(db, actor.id, "admin.user.role", "user", target.id, ip=ip, old=old.value, new=role.value)


async def reset_password(db: AsyncSession, actor: User, target: User, ip: str | None = None) -> str:
    """A new random password, shown to the admin once; every panel session of the user ends."""
    ensure_can_manage(actor, target)
    password = secrets.token_urlsafe(12)
    target.password_hash = hash_password(password)
    await revoke_all(db, target.id)
    audit(db, actor.id, "admin.user.reset_password", "user", target.id, ip=ip)
    return password


async def end_sessions(db: AsyncSession, actor: User, target: User, ip: str | None = None) -> None:
    """Log the user out everywhere (an access token already issued works until it expires, 15 minutes at most)."""
    ensure_can_manage(actor, target, self_ok=True)
    await revoke_all(db, target.id)
    audit(db, actor.id, "admin.user.logout", "user", target.id, ip=ip)


async def set_note(db: AsyncSession, actor: User, target: User, note: str | None, ip: str | None = None) -> None:
    ensure_can_manage(actor, target, self_ok=True)
    target.admin_note = note.strip() if note and note.strip() else None
    audit(db, actor.id, "admin.user.note", "user", target.id, ip=ip, length=len(target.admin_note or ""))
