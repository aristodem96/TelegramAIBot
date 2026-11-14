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


# ---- account limits (owner decision 2026-11-10): edited in the admin area, `.env` gives the defaults ----

ACCOUNT_LIMITS = "account_limits"
# Field -> the `.env` setting that is its default. Every value is per account unless the name says otherwise.
LIMIT_DEFAULTS = {
    # sending to groups / comments under channel posts (campaigns), overridden per account by TgAccount.max_*
    "tg_max_messages_per_hour": "tg_max_messages_per_hour",
    "tg_max_messages_per_day": "tg_max_messages_per_day",
    "tg_max_comments_per_hour": "tg_max_comments_per_hour",
    "tg_max_comments_per_day": "tg_max_comments_per_day",
    # private messages to a campaign's list of people (ADR-044)
    "tg_max_direct_per_hour": "tg_max_direct_per_hour",
    "tg_max_direct_per_day": "tg_max_direct_per_day",
    "interaction_max_messages_per_hour": "interaction_max_messages_per_hour",
    "interaction_max_messages_per_day": "interaction_max_messages_per_day",
    "interaction_max_new_dialogs_per_day": "interaction_max_new_dialogs_per_day",
    "interaction_max_active_dialogs": "interaction_max_active_dialogs",
    "interaction_max_messages_per_group_day": "interaction_max_messages_per_group_day",
    "auto_reply_max_per_hour": "auto_reply_max_per_hour",
    "auto_reply_max_per_day": "auto_reply_max_per_day",
}
LIMIT_MIN = {"interaction_max_active_dialogs": 1}  # 0 would stop every dialog; the others may be 0 (= off)
LIMIT_MAX = 100_000


def default_limits() -> dict[str, int]:
    from app.core.config import get_settings

    settings = get_settings()
    return {field: int(getattr(settings, env)) for field, env in LIMIT_DEFAULTS.items()}


async def account_limits(db: AsyncSession) -> dict[str, int]:
    """The limits in force: the owner's values from the admin area over the `.env` defaults. Read on every step, so a
    change works at once (no restart)."""
    stored = await get_setting(db, ACCOUNT_LIMITS) or {}
    return default_limits() | {k: int(v) for k, v in stored.items() if k in LIMIT_DEFAULTS and v is not None}
