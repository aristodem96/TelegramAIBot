"""Reads the owner's replies from the bot chat (`getUpdates` long polling) inside the `monitor` container (ADR-052).
The offset lives in Redis, so a restart neither loses nor repeats replies."""

import asyncio
import logging
from typing import Any

from app.db.session import SessionFactory
from app.services.support.bot import TelegramBot
from app.services.support.chat import handle_update

log = logging.getLogger("support.poller")

OFFSET_KEY = "support:tg_offset"
RETRY_SECONDS = 15


async def poll_once(redis: Any, bot: TelegramBot) -> bool:
    """One long-polling round; false when the Bot API call failed."""
    raw = await redis.get(OFFSET_KEY)
    updates = await bot.updates(int(raw) if raw else None)
    if updates is None:
        return False
    for update in updates:
        try:
            async with SessionFactory() as db:
                result = await handle_update(db, update, bot, bot.chat_id)
            log.info("bot update %s: %s", update.get("update_id"), result)
        except Exception:  # noqa: BLE001 - one bad update must not stop the others
            log.exception("bot update %s failed", update.get("update_id"))
        await redis.set(OFFSET_KEY, int(update["update_id"]) + 1)
    return True


async def run(redis: Any, bot: TelegramBot) -> None:
    while True:
        try:
            ok = await poll_once(redis, bot)
        except Exception:  # noqa: BLE001 - the poller must keep going
            log.exception("support polling failed")
            ok = False
        if not ok:
            await asyncio.sleep(RETRY_SECONDS)
