"""Link previews for the panel: "what is behind this link" checked by one account in the worker, results kept in Redis
for a short time. The API cannot connect an account itself (two connections kill a session), so it queues a job and the
panel polls the result."""

import json
import secrets
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from redis.asyncio import Redis
from telethon import TelegramClient

from app.services.telegram.join_links import LinkError, parse_link
from app.services.telegram.joiner import classify_join_error, preview_link

PREVIEW_TTL_SECONDS = 900
MAX_PREVIEW_LINKS = 20
_KEY = "join_preview:{}"

EntryStatus = Literal["pending", "ok", "failed"]


@dataclass
class PreviewEntry:
    raw: str
    link: str | None = None  # normalised link; None when it could not be parsed
    kind: str | None = None
    status: EntryStatus = "pending"
    title: str | None = None
    members_count: int | None = None
    already: bool = False
    request_needed: bool = False
    chats: list[dict[str, Any]] = field(default_factory=list)  # folders: [{tg_chat_id, title, is_member}]
    error_code: str | None = None
    error_text: str | None = None


@dataclass
class PreviewState:
    id: str
    user_id: int
    account_id: int
    entries: list[PreviewEntry]

    @property
    def finished(self) -> bool:
        return all(e.status != "pending" for e in self.entries)


def new_preview(user_id: int, account_id: int, raw_links: list[str]) -> PreviewState:
    """Entries for the links: unparsable ones fail at once, duplicates are dropped, the rest wait for the worker."""
    entries: list[PreviewEntry] = []
    seen: set[str] = set()
    for raw in raw_links:
        try:
            link = parse_link(raw)
        except LinkError as exc:
            entries.append(PreviewEntry(raw=raw, status="failed", error_code="INVALID_LINK", error_text=str(exc)))
            continue
        if str(link) in seen:
            continue
        seen.add(str(link))
        entries.append(PreviewEntry(raw=raw, link=str(link), kind=link.kind.value))
    return PreviewState(secrets.token_urlsafe(12), user_id, account_id, entries)


class PreviewStore:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def save(self, state: PreviewState) -> None:
        await self._redis.set(_KEY.format(state.id), json.dumps(asdict(state)), ex=PREVIEW_TTL_SECONDS)

    async def get(self, preview_id: str) -> PreviewState | None:
        raw = await self._redis.get(_KEY.format(preview_id))
        if raw is None:
            return None
        data = json.loads(raw)
        return PreviewState(
            data["id"], data["user_id"], data["account_id"], [PreviewEntry(**e) for e in data["entries"]]
        )


async def run_preview(store: PreviewStore, state: PreviewState, client: TelegramClient) -> None:
    """Check the pending links one by one, saving after each so the panel shows progress. A FloodWait, a restricted or
    a dead account ends the run: the rest fails with the same reason instead of making it worse."""
    stop: tuple[str, str] | None = None
    for entry in state.entries:
        if entry.status != "pending":
            continue
        if stop is not None:
            entry.status, entry.error_code, entry.error_text = "failed", *stop
            continue
        try:
            link = parse_link(entry.link or entry.raw)
            p = await preview_link(client, link)
        except Exception as exc:  # noqa: BLE001 - every Telegram error is classified for the user
            info = classify_join_error(exc)
            entry.status, entry.error_code, entry.error_text = "failed", info.code, info.message
            if info.action in ("wait", "stop", "dead"):
                stop = (info.code, info.message)
        else:
            entry.status, entry.title, entry.members_count = "ok", p.title, p.members_count
            entry.already, entry.request_needed = p.already, p.request_needed
            entry.chats = [asdict(c) for c in p.chats]
        await store.save(state)
    await store.save(state)
