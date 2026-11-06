"""Helpers to record account events (analytics) and audit log entries (security)."""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountEvent, AuditLog
from app.models.enums import AccountEventType


def account_event(db: AsyncSession, account_id: int, type_: AccountEventType, **data: Any) -> None:
    db.add(AccountEvent(account_id=account_id, type=type_, data=data or None))


def audit(
    db: AsyncSession,
    actor_user_id: int | None,
    action: str,
    target_type: str | None = None,
    target_id: int | None = None,
    ip: str | None = None,
    **data: Any,
) -> None:
    db.add(
        AuditLog(
            actor_user_id=actor_user_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            ip=ip,
            data=data or None,
        )
    )


async def list_account_events(
    db: AsyncSession,
    account_id: int,
    *,
    types: list[AccountEventType] | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[AccountEvent], int]:
    """The account's journal, newest first. The caller checks that the account belongs to the user."""
    where = [AccountEvent.account_id == account_id]
    if types:
        where.append(AccountEvent.type.in_(types))
    total = await db.scalar(select(func.count()).select_from(AccountEvent).where(*where)) or 0
    rows = await db.scalars(
        select(AccountEvent)
        .where(*where)
        .order_by(AccountEvent.created_at.desc(), AccountEvent.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(rows), total
