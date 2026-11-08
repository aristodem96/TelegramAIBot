from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import func, or_, select

from app.api.deps import Db, Paging
from app.models import AuditLog, User
from app.schemas.admin import AuditOut
from app.schemas.common import Page

router = APIRouter(prefix="/audit", tags=["admin"])


@router.get("")
async def list_audit(
    db: Db,
    paging: Paging,
    actor_id: Annotated[int | None, Query(description="Who did it")] = None,
    action: Annotated[str | None, Query(max_length=64, description="Exact action, e.g. `admin.user.block`")] = None,
    admin_only: Annotated[bool, Query(description="Only actions of the admin area (`admin.*`)")] = False,
    target_type: Annotated[str | None, Query(max_length=32)] = None,
    target_id: int | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    q: Annotated[str | None, Query(max_length=100, description="Part of the action or of the actor's e-mail")] = None,
) -> Page[AuditOut]:
    """The audit log, newest first. Entries are never changed or removed through the API."""
    where = []
    if actor_id is not None:
        where.append(AuditLog.actor_user_id == actor_id)
    if action:
        where.append(AuditLog.action == action)
    if admin_only:
        where.append(AuditLog.action.like("admin.%"))
    if target_type:
        where.append(AuditLog.target_type == target_type)
    if target_id is not None:
        where.append(AuditLog.target_id == target_id)
    if date_from:
        where.append(AuditLog.created_at >= date_from)
    if date_to:
        where.append(AuditLog.created_at < date_to)
    if q and q.strip():
        like = f"%{q.strip().replace('%', r'\%').replace('_', r'\_')}%"
        where.append(or_(AuditLog.action.ilike(like), User.email.ilike(like)))
    base = select(AuditLog).outerjoin(User, User.id == AuditLog.actor_user_id).where(*where)
    total = await db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = (
        await db.execute(
            select(AuditLog, User.email)
            .outerjoin(User, User.id == AuditLog.actor_user_id)
            .where(*where)
            .order_by(AuditLog.id.desc())
            .limit(paging.limit)
            .offset(paging.offset)
        )
    ).all()
    items = [
        AuditOut(
            id=row.id,
            created_at=row.created_at,
            actor_id=row.actor_user_id,
            actor_email=email,
            action=row.action,
            target_type=row.target_type,
            target_id=row.target_id,
            data=row.data,
            ip=row.ip,
        )
        for row, email in rows
    ]
    return Page[AuditOut](items=items, total=total, limit=paging.limit, offset=paging.offset)


@router.get("/actions")
async def audit_actions(db: Db) -> list[str]:
    """Every action name that occurs in the log (for the filter)."""
    return list(await db.scalars(select(AuditLog.action).distinct().order_by(AuditLog.action)))
