"""Rate limits shared by several routers."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import LimitKind
from app.services.auth import Throttle
from app.services.billing.limits import check_limit

AI_REQUESTS_PER_HOUR = 60  # a safety net against loops; the tariff limit on tokens comes with billing


async def check_ai_rate(user_id: int, throttle: Throttle, db: AsyncSession) -> None:
    """Every request that calls the AI counts: generation, editing, personas, profile filling (429 when over; 402 when
    the plan's AI quota or the subscription is over)."""
    await check_limit(db, user_id, LimitKind.AI_GENERATIONS)
    key = f"throttle:ai:{user_id}"
    await throttle.check(key, AI_REQUESTS_PER_HOUR)
    await throttle.hit(key, 3600)
