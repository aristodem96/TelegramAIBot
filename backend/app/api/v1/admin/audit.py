from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import func, or_, select

from app.api.deps import Db, Paging
from app.models import AuditLog, User
from app.schemas.admin import AuditActor, AuditOut
from app.schemas.common import Page

router = APIRouter(prefix="/audit", tags=["admin"])

ACTORS_MAX = 500


def audit_select() -> Any:
    """Entries with their actor's e-mail and Telegram username (users registered through Telegram have no e-mail)."""
    return select(AuditLog, User.email, User.username).outerjoin(User, User.id == AuditLog.actor_user_id)


def audit_rows(rows: Sequence[Any]) -> list[AuditOut]:
    return [
        AuditOut(
            id=row.id,
            created_at=row.created_at,
            actor_id=row.actor_user_id,
            actor_email=email,
            actor_username=username,
            action=row.action,
            target_type=row.target_type,
            target_id=row.target_id,
            data=row.data,
            ip=row.ip,
        )
        for row, email, username in rows
    ]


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
    q: Annotated[
        str | None,
        Query(max_length=100, description="Part of the action or of the actor's e-mail / username, or the actor's id"),
    ] = None,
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
        text = q.strip()
        like = f"%{text.lstrip('@').replace('%', r'\%').replace('_', r'\_')}%"
        match = [AuditLog.action.ilike(like), User.email.ilike(like), User.username.ilike(like)]
        if text.lstrip("#").isdigit():
            match.append(AuditLog.actor_user_id == int(text.lstrip("#")))
        where.append(or_(*match))
    base = select(AuditLog).outerjoin(User, User.id == AuditLog.actor_user_id).where(*where)
    total = await db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = (
        await db.execute(
            audit_select().where(*where).order_by(AuditLog.id.desc()).limit(paging.limit).offset(paging.offset)
        )
    ).all()
    return Page[AuditOut](items=audit_rows(rows), total=total, limit=paging.limit, offset=paging.offset)


@router.get("/actions")
async def audit_actions(db: Db) -> list[str]:
    """Every action name that occurs in the log (for the filter)."""
    return list(await db.scalars(select(AuditLog.action).distinct().order_by(AuditLog.action)))


@router.get("/actors")
async def audit_actors(db: Db) -> list[AuditActor]:
    """Users who have entries in the log, the most recently active first (for the filter by user)."""
    last = func.max(AuditLog.created_at)
    rows = (
        await db.execute(
            select(User.id, User.email, User.username, func.count(AuditLog.id), last)
            .join(AuditLog, AuditLog.actor_user_id == User.id)
            .group_by(User.id)
            .order_by(last.desc())
            .limit(ACTORS_MAX)
        )
    ).all()
    return [AuditActor(id=i, email=e, username=u, entries=n, last_at=at) for i, e, u, n, at in rows]
