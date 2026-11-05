"""Helpers to record account events (analytics) and audit log entries (security)."""

from typing import Any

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
