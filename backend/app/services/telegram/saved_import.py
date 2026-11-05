"""Import a post composed in Telegram ("Saved Messages") with all formatting, Premium emoji and media."""

import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon.tl.types import Message

from app.models import Post
from app.models.enums import PostSource
from app.services.media.storage import post_media_item, save_media_path
from app.services.posting.formatting import entities_from_tl, has_custom_emoji

ALBUM_SCAN = 20  # messages around the chosen one to find the rest of its album


class ImportError_(Exception):
    pass


@dataclass
class SavedItem:
    message_id: int  # id to import (for albums: any message of the album)
    date: datetime
    preview: str
    media: list[str]  # media kinds, e.g. ["photo", "photo"]


def _kind(m: Message) -> str | None:
    if m.photo:
        return "photo"
    if m.gif:
        return "animation"
    if m.video:
        return "video"
    if m.audio or m.voice:
        return "audio"
    if m.document:
        return "document"
    return None


def group_saved(messages: list[Message]) -> list[SavedItem]:
    """Newest-first Saved Messages -> list of importable posts (an album is one item)."""
    items: list[SavedItem] = []
    by_group: dict[int, SavedItem] = {}
    for m in messages:
        if not isinstance(m, Message):
            continue
        kind = _kind(m)
        if m.grouped_id is not None and m.grouped_id in by_group:
            item = by_group[m.grouped_id]
            item.media.insert(0, kind or "?")
            if m.message and not item.preview:
                item.preview = m.message[:80]
            continue
        item = SavedItem(m.id, m.date, (m.message or "")[:80], [kind] if kind else [])
        if not item.preview and not item.media:
            continue
        if m.grouped_id is not None:
            by_group[m.grouped_id] = item
        items.append(item)
    return items


async def list_saved(client: TelegramClient, limit: int = 20) -> list[SavedItem]:
    return group_saved(list(await client.get_messages("me", limit=limit)))


async def _album(client: TelegramClient, message: Message) -> list[Message]:
    if message.grouped_id is None:
        return [message]
    around = await client.get_messages("me", min_id=message.id - ALBUM_SCAN, max_id=message.id + ALBUM_SCAN)
    album = [m for m in around if isinstance(m, Message) and m.grouped_id == message.grouped_id]
    return sorted(album, key=lambda m: m.id)


async def import_saved_message(
    db: AsyncSession, client: TelegramClient, user_id: int, message_id: int, title: str | None = None
) -> Post:
    message = await client.get_messages("me", ids=message_id)
    if message is None or not isinstance(message, Message):
        raise ImportError_(f"Message {message_id} not found in Saved Messages")
    parts = await _album(client, message)
    captioned = next((m for m in parts if m.message), parts[0])

    media = []
    with tempfile.TemporaryDirectory() as tmp:
        for m in parts:
            kind = _kind(m)
            if kind is None:
                continue
            path = Path(await client.download_media(m, file=tmp + "/"))
            name = (m.file.name if m.file and m.file.name else None) or f"{kind}_{m.id}{m.file.ext or ''}"
            stored = await save_media_path(
                db, user_id, name, path, as_document=kind == "document", mime=m.file.mime_type if m.file else None
            )
            if kind in ("animation", "video", "audio") and stored.kind != kind:
                stored.kind = kind  # trust Telegram's classification of the original message
            media.append(post_media_item(stored))

    entities = entities_from_tl(captioned.entities)
    post = Post(
        user_id=user_id,
        title=title or (captioned.message or "Imported post")[:60],
        text=captioned.message or "",
        entities=entities,
        media=media,
        has_premium_content=has_custom_emoji(entities),
        source=PostSource.IMPORT,
    )
    db.add(post)
    await db.flush()
    return post
