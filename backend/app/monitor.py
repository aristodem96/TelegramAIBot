"""Entry point of the `monitor` container: `python -m app.monitor` (ADR-029)."""

import asyncio
import logging

import httpx
from redis.asyncio import Redis

from app.core.config import get_settings
from app.services import monitor
from app.services.support import poller
from app.services.support.bot import make_bot


async def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    redis = Redis.from_url(settings.redis_url)
    async with httpx.AsyncClient() as http:
        send = monitor.telegram_sender(http)
        logging.getLogger("monitor").info("started; alerts to Telegram: %s", "on" if send else "off (log only)")
        # Live support (ADR-052): the owner's replies in the bot chat reach the visitors.
        bot = make_bot(http)
        replies = asyncio.create_task(poller.run(redis, bot)) if bot else None  # noqa: F841 - runs for the process
        while True:
            try:
                await monitor.tick(redis, http, send)
            except Exception:  # noqa: BLE001 - the watcher itself must not stop
                logging.getLogger("monitor").exception("a check round failed")
            await asyncio.sleep(settings.monitor_interval_seconds)


if __name__ == "__main__":
    asyncio.run(main())
