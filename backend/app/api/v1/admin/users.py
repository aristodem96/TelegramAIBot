from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query, Request
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.billing_views import payment_out, subscription_out
from app.api.deps import Admin, Db, Owner, Paging, client_ip
from app.api.errors import NotFound
from app.core.config import get_settings
from app.models import AiUsage, AuditLog, Campaign, Payment, Plan, Post, Publication, Subscription, TgAccount, User
from app.models.enums import CampaignStatus, PublicationStatus, SubscriptionState, UserRole, UserStatus
from app.schemas.admin import (
    AdminUserDetail,
    AdminUserRow,
    AuditOut,
    BlockIn,
    GrantIn,
    NoteIn,
    PasswordResetOut,
    RestrictionsIn,
    RoleIn,
    StoppedOut,
    UserCounts,
)
from app.schemas.common import Page
from app.services.admin import users as service
from app.services.billing.subscription import state_of

router = APIRouter(prefix="/users", tags=["admin"])

SORTS = {"id": User.id, "created_at": User.created_at, "last_login_at": User.last_login_at, "email": User.email}


async def _user(db: AsyncSession, user_id: int) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise NotFound("User")
    return user


async def _grouped(db: AsyncSession, query) -> dict[int, int]:
    return {user_id: int(n) for user_id, n in (await db.execute(query)).all()}


async def _rows(db: AsyncSession, users: list[tuple[User, Subscription | None, Plan | None]]) -> list[AdminUserRow]:
    """List rows with the numbers that tell an admin what the user does (for the users on one page only)."""
    ids = [u.id for u, _, _ in users]
    now = datetime.now(UTC)
    week = now - timedelta(days=7)
    accounts = await _grouped(
        db, select(TgAccount.user_id, func.count()).where(TgAccount.user_id.in_(ids)).group_by(TgAccount.user_id)
    )
    campaigns = await _grouped(
        db,
        select(Campaign.user_id, func.count())
        .where(Campaign.user_id.in_(ids), Campaign.status == CampaignStatus.ACTIVE)
        .group_by(Campaign.user_id),
    )

    async def sends(status: PublicationStatus) -> dict[int, int]:
        return await _grouped(
            db,
            select(Publication.user_id, func.count())
            .where(Publication.user_id.in_(ids), Publication.status == status, Publication.scheduled_at >= week)
            .group_by(Publication.user_id),
        )

    sent, failed = await sends(PublicationStatus.SENT), await sends(PublicationStatus.FAILED)
    grace_days = get_settings().billing_grace_days
    rows = []
    for user, sub, plan in users:
        rows.append(
            AdminUserRow(
                id=user.id,
                email=user.email,
                username=user.username,
                role=user.role,
                status=user.status,
                created_at=user.created_at,
                last_login_at=user.last_login_at,
                plan_code=plan.code if plan else None,
                plan_state=state_of(sub, now, grace_days) if sub else SubscriptionState.EXPIRED,
                active_until=sub.active_until if sub else None,
                accounts=accounts.get(user.id, 0),
                active_campaigns=campaigns.get(user.id, 0),
                sent_7d=sent.get(user.id, 0),
                failed_7d=failed.get(user.id, 0),
                has_note=bool(user.admin_note),
                restricted=bool(user.limit_overrides or user.restrictions),
            )
        )
    return rows


@router.get("")
async def list_users(
    db: Db,
    paging: Paging,
    q: Annotated[str | None, Query(max_length=100, description="E-mail, username, user id or Telegram id")] = None,
    role: UserRole | None = None,
    status: UserStatus | None = None,
    plan: Annotated[str | None, Query(max_length=32, description="Plan code")] = None,
    plan_state: SubscriptionState | None = None,
    registered_from: datetime | None = None,
    registered_to: datetime | None = None,
    active_days: Annotated[int | None, Query(ge=1, le=365, description="Had sends in the last N days")] = None,
    min_accounts: Annotated[int | None, Query(ge=1)] = None,
    sort: Annotated[str, Query(pattern="^-?(id|created_at|last_login_at|email)$")] = "-id",
) -> Page[AdminUserRow]:
    """Users with their plan and activity. Filters combine; `sort` takes a field, `-` for descending."""
    where = service.user_filters(
        q=q, role=role, status=status, plan=plan, state=plan_state, registered_from=registered_from,
        registered_to=registered_to, active_days=active_days, min_accounts=min_accounts,
    )  # fmt: skip
    base = (
        select(User, Subscription, Plan)
        .outerjoin(Subscription, Subscription.user_id == User.id)
        .outerjoin(Plan, Plan.id == Subscription.plan_id)
        .where(*where)
    )
    total = await db.scalar(select(func.count()).select_from(base.with_only_columns(User.id).subquery())) or 0
    column = SORTS[sort.lstrip("-")]
    order = column.desc().nulls_last() if sort.startswith("-") else column.asc().nulls_last()
    found = (await db.execute(base.order_by(order, User.id.desc()).limit(paging.limit).offset(paging.offset))).all()
    items = await _rows(db, [(u, s, p) for u, s, p in found])
    return Page[AdminUserRow](items=items, total=total, limit=paging.limit, offset=paging.offset)


async def _detail(db: AsyncSession, user_id: int) -> AdminUserDetail:
    found = (
        await db.execute(
            select(User, Subscription, Plan)
            .outerjoin(Subscription, Subscription.user_id == User.id)
            .outerjoin(Plan, Plan.id == Subscription.plan_id)
            .where(User.id == user_id)
        )
    ).one_or_none()
    if found is None:
        raise NotFound("User")
    user, sub, plan = found
    row = (await _rows(db, [(user, sub, plan)]))[0]

    async def count(model, *where) -> int:
        return await db.scalar(select(func.count()).select_from(model).where(*where)) or 0

    counts = UserCounts(
        accounts=row.accounts,
        posts=await count(Post, Post.user_id == user.id),
        campaigns=await count(Campaign, Campaign.user_id == user.id),
        active_campaigns=row.active_campaigns,
        publications=await count(Publication, Publication.user_id == user.id),
        ai_requests=await count(AiUsage, AiUsage.user_id == user.id),
    )
    payments = list(
        await db.scalars(select(Payment).where(Payment.user_id == user.id).order_by(Payment.id.desc()).limit(20))
    )
    entries = (
        await db.execute(
            select(AuditLog, User.email)
            .outerjoin(User, User.id == AuditLog.actor_user_id)
            .where(
                or_(
                    AuditLog.actor_user_id == user.id,
                    and_(AuditLog.target_type == "user", AuditLog.target_id == user.id),
                )
            )
            .order_by(AuditLog.id.desc())
            .limit(20)
        )
    ).all()
    return AdminUserDetail(
        **row.model_dump(),
        tg_user_id=user.tg_user_id,
        timezone=user.timezone,
        blocked_reason=user.blocked_reason,
        admin_note=user.admin_note,
        limit_overrides=user.limit_overrides or {},
        restrictions=user.restrictions or [],  # type: ignore[arg-type]
        subscription=await subscription_out(db, user.id),
        counts=counts,
        payments=[await payment_out(db, p) for p in payments],
        audit=[
            AuditOut(
                id=e.id,
                created_at=e.created_at,
                actor_id=e.actor_user_id,
                actor_email=email,
                action=e.action,
                target_type=e.target_type,
                target_id=e.target_id,
                data=e.data,
                ip=e.ip,
            )  # fmt: skip
            for e, email in entries
        ],
    )


@router.get("/{user_id}")
async def get_user(user_id: int, db: Db) -> AdminUserDetail:
    """The user's card: profile, subscription and limits in use, own limits, payments, recent audit entries."""
    return await _detail(db, user_id)


@router.post("/{user_id}/block")
async def block_user(user_id: int, body: BlockIn, admin: Admin, db: Db, request: Request) -> AdminUserDetail:
    """Forbid login with a reason, end the sessions, pause campaigns and interaction groups."""
    await service.block_user(db, admin, await _user(db, user_id), body.reason.strip(), client_ip(request))
    await db.commit()
    return await _detail(db, user_id)


@router.post("/{user_id}/unblock")
async def unblock_user(user_id: int, admin: Admin, db: Db, request: Request) -> AdminUserDetail:
    await service.unblock_user(db, admin, await _user(db, user_id), client_ip(request))
    await db.commit()
    return await _detail(db, user_id)


@router.put("/{user_id}/restrictions")
async def set_restrictions(
    user_id: int, body: RestrictionsIn, admin: Admin, db: Db, request: Request
) -> AdminUserDetail:
    """Own limits (a number or `null` = unlimited, instead of the plan's) and forbidden features (`ai`, `new_accounts`,
    `new_campaigns`). The whole set is replaced."""
    await service.set_restrictions(
        db, admin, await _user(db, user_id), body.limit_overrides, body.restrictions, client_ip(request)
    )
    await db.commit()
    return await _detail(db, user_id)


@router.post("/{user_id}/subscription")
async def grant_subscription(user_id: int, body: GrantIn, admin: Admin, db: Db, request: Request) -> AdminUserDetail:
    """Give or extend a plan by hand: the same plan is extended by `days`, another one starts now."""
    await service.grant_subscription(db, admin, await _user(db, user_id), body.plan_code, body.days, client_ip(request))
    await db.commit()
    return await _detail(db, user_id)


@router.post("/{user_id}/stop-campaigns")
async def stop_campaigns(user_id: int, admin: Admin, db: Db, request: Request) -> StoppedOut:
    n = await service.stop_campaigns(db, admin, await _user(db, user_id), client_ip(request))
    await db.commit()
    return StoppedOut(stopped=n)


@router.put("/{user_id}/role")
async def set_role(user_id: int, body: RoleIn, owner: Owner, db: Db, request: Request) -> AdminUserDetail:
    """Owner only; not for yourself."""
    await service.set_role(db, owner, await _user(db, user_id), body.role, client_ip(request))
    await db.commit()
    return await _detail(db, user_id)


@router.post("/{user_id}/reset-password")
async def reset_password(user_id: int, admin: Admin, db: Db, request: Request) -> PasswordResetOut:
    """A new random password (returned once) and every session of the user ends."""
    password = await service.reset_password(db, admin, await _user(db, user_id), client_ip(request))
    await db.commit()
    return PasswordResetOut(temporary_password=password)


@router.post("/{user_id}/logout", status_code=204)
async def end_sessions(user_id: int, admin: Admin, db: Db, request: Request) -> None:
    await service.end_sessions(db, admin, await _user(db, user_id), client_ip(request))
    await db.commit()


@router.put("/{user_id}/note")
async def set_note(user_id: int, body: NoteIn, admin: Admin, db: Db, request: Request) -> AdminUserDetail:
    await service.set_note(db, admin, await _user(db, user_id), body.note, client_ip(request))
    await db.commit()
    return await _detail(db, user_id)
