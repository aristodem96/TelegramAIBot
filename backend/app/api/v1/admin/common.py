"""Small helpers shared by the admin routers."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from app.models import AuditLog, User
from app.schemas.admin import AuditOut


async def grouped(db: AsyncSession, query: Select) -> dict[int, int]:
    """Rows `(key, number)` as a dict."""
    return {key: int(n) for key, n in (await db.execute(query)).all()}


async def emails(db: AsyncSession, user_ids: set[int]) -> dict[int, str | None]:
    if not user_ids:
        return {}
    return {uid: email for uid, email in (await db.execute(select(User.id, User.email).where(User.id.in_(user_ids))))}


async def audit_of(db: AsyncSession, target_type: str, target_id: int, limit: int = 20) -> list[AuditOut]:
    """The latest audit entries about one object (newest first)."""
    entries = (
        await db.execute(
            select(AuditLog, User.email)
            .outerjoin(User, User.id == AuditLog.actor_user_id)
            .where(AuditLog.target_type == target_type, AuditLog.target_id == target_id)
            .order_by(AuditLog.id.desc())
            .limit(limit)
        )
    ).all()
    return [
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
    ]
