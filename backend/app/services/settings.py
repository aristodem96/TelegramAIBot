"""Settings the owner edits in the admin area: announcement and maintenance mode (ADR-027)."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ServiceSetting

ANNOUNCEMENT = "announcement"
MAINTENANCE = "maintenance"
LANGUAGES = ("uk", "en", "ru")


async def get_setting(db: AsyncSession, key: str) -> dict[str, Any] | None:
    row = await db.get(ServiceSetting, key)
    return dict(row.value) if row else None


async def set_setting(db: AsyncSession, key: str, value: dict[str, Any], user_id: int | None) -> None:
    row = await db.get(ServiceSetting, key)
    if row is None:
        db.add(ServiceSetting(key=key, value=value, updated_by=user_id))
    else:
        row.value, row.updated_by = value, user_id
    await db.flush()


async def maintenance_on(db: AsyncSession) -> bool:
    """While it is on nothing is sent: no sends are planned, planned ones wait, accounts do not talk to each other."""
    value = await get_setting(db, MAINTENANCE)
    return bool(value and value.get("enabled"))
