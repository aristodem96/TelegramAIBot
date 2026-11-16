"""The owner's side of live support (ADR-052): the alert bot (`ALERT_BOT_TOKEN`, chat `ALERT_CHAT_ID`) brings the
visitors' messages to the owner, and the owner's replies to them come back through `getUpdates` (the `monitor`
container polls). The token never appears in logs."""

import logging
from typing import Any, Protocol

import httpx

from app.core.config import get_settings

log = logging.getLogger("support.bot")


class SupportBot(Protocol):
    async def send(self, text: str, reply_to: int | None = None) -> int | None: ...

    async def react(self, message_id: int) -> None: ...


class TelegramBot:
    """Bot API calls over httpx; every failure is logged and swallowed (support must not break the site)."""

    def __init__(self, token: str, chat_id: str, http: httpx.AsyncClient | None = None) -> None:
        self._base = f"https://api.telegram.org/bot{token}"
        self.chat_id = chat_id
        self._http = http

    async def _call(self, method: str, payload: dict[str, Any], timeout: float = 15) -> Any:  # noqa: ASYNC109
        try:
            if self._http is not None:
                response = await self._http.post(f"{self._base}/{method}", json=payload, timeout=timeout)
            else:
                async with httpx.AsyncClient() as http:
                    response = await http.post(f"{self._base}/{method}", json=payload, timeout=timeout)
        except httpx.HTTPError as exc:
            log.warning("bot %s failed: %s", method, type(exc).__name__)
            return None
        if response.status_code != 200:
            log.warning("bot %s answered HTTP %s: %s", method, response.status_code, response.text[:200])
            return None
        return response.json().get("result")

    async def send(self, text: str, reply_to: int | None = None) -> int | None:
        payload: dict[str, Any] = {
            "chat_id": self.chat_id,
            "text": text[:4000],
            "link_preview_options": {"is_disabled": True},
        }
        if reply_to:
            payload["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
        result = await self._call("sendMessage", payload)
        return int(result["message_id"]) if isinstance(result, dict) and "message_id" in result else None

    async def react(self, message_id: int) -> None:
        await self._call(
            "setMessageReaction",
            {"chat_id": self.chat_id, "message_id": message_id, "reaction": [{"type": "emoji", "emoji": "👍"}]},
        )

    async def updates(self, offset: int | None, timeout: int = 50) -> list[dict[str, Any]] | None:  # noqa: ASYNC109
        """Long polling; `None` when the call failed (the caller waits before trying again)."""
        payload: dict[str, Any] = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            payload["offset"] = offset
        result = await self._call("getUpdates", payload, timeout=timeout + 10)
        return result if isinstance(result, list) else None


def make_bot(http: httpx.AsyncClient | None = None) -> TelegramBot | None:
    """The bot, or `None` when it is not configured (live support then lives in the admin area only)."""
    settings = get_settings()
    if not settings.alert_bot_token or not settings.alert_chat_id:
        return None
    return TelegramBot(settings.alert_bot_token.get_secret_value(), settings.alert_chat_id, http)
