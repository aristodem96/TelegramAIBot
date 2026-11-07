"""Rate limits shared by several routers."""

from app.services.auth import Throttle

AI_REQUESTS_PER_HOUR = 60  # a safety net against loops; the tariff limit on tokens comes with billing


async def check_ai_rate(user_id: int, throttle: Throttle) -> None:
    """Every request that calls the AI counts: generation, editing, personas, profile filling (429 when over)."""
    key = f"throttle:ai:{user_id}"
    await throttle.check(key, AI_REQUESTS_PER_HOUR)
    await throttle.hit(key, 3600)
