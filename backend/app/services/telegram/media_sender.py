"""Sending posts with media (single file or album) with a per-account upload cache."""

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon import errors as tg_errors
from telethon.tl.types import InputDocument, InputPhoto, Message, TypeInputPeer

from app.models import MediaFile, MediaUploadCache
from app.services.media.storage import path_for

# Errors meaning a cached reference is no longer valid: drop the cache and upload again.
STALE_REFERENCE_ERRORS = (
    tg_errors.FileReferenceExpiredError,
    tg_errors.FileReferenceInvalidError,
    tg_errors.MediaEmptyError,
)


class MediaMissing(Exception):
    pass


def album_captions(text: str, entities: list[Any], count: int) -> tuple[list[str], list[list[Any]]]:
    """Caption goes to the first item only, so Telegram shows it as the album caption."""
    captions = [text] + [""] * (count - 1)
    formatting: list[list[Any]] = [entities] + [[] for _ in range(count - 1)]
    return captions, formatting


def _cached_input(cache: MediaUploadCache) -> InputPhoto | InputDocument:
    ref = bytes.fromhex(cache.file_reference)
    if cache.tg_type == "photo":
        return InputPhoto(id=cache.tg_id, access_hash=cache.access_hash, file_reference=ref)
    return InputDocument(id=cache.tg_id, access_hash=cache.access_hash, file_reference=ref)


def _cache_from_message(account_id: int, media_id: int, message: Message) -> MediaUploadCache | None:
    if message.photo is not None:
        p = message.photo
        return MediaUploadCache(account_id=account_id, media_id=media_id, tg_type="photo", tg_id=p.id,
                                access_hash=p.access_hash, file_reference=p.file_reference.hex())  # fmt: skip
    if message.document is not None:
        d = message.document
        return MediaUploadCache(account_id=account_id, media_id=media_id, tg_type="document", tg_id=d.id,
                                access_hash=d.access_hash, file_reference=d.file_reference.hex())  # fmt: skip
    return None


class MediaSender:
    def __init__(self, db: AsyncSession, client: TelegramClient, account_id: int) -> None:
        self.db = db
        self.client = client
        self.account_id = account_id

    async def _load(self, items: list[dict[str, Any]]) -> list[MediaFile]:
        ids = [int(i["media_id"]) for i in items]
        files = {m.id: m for m in await self.db.scalars(select(MediaFile).where(MediaFile.id.in_(ids)))}
        missing = [i for i in ids if i not in files or not path_for(files[i]).exists()]
        if missing:
            raise MediaMissing(f"Media files not found in storage: {missing}")
        return [files[i] for i in ids]

    async def _inputs(self, files: list[MediaFile], use_cache: bool) -> list[Any]:
        cached: dict[int, MediaUploadCache] = {}
        if use_cache:
            rows = await self.db.scalars(
                select(MediaUploadCache).where(
                    MediaUploadCache.account_id == self.account_id,
                    MediaUploadCache.media_id.in_([f.id for f in files]),
                )
            )
            cached = {c.media_id: c for c in rows}
        return [_cached_input(cached[f.id]) if f.id in cached else str(path_for(f)) for f in files]

    async def _store_cache(self, files: list[MediaFile], messages: list[Message]) -> None:
        await self.db.execute(
            delete(MediaUploadCache).where(
                MediaUploadCache.account_id == self.account_id,
                MediaUploadCache.media_id.in_([f.id for f in files]),
            )
        )
        for f, m in zip(files, messages, strict=False):
            entry = _cache_from_message(self.account_id, f.id, m)
            if entry is not None:
                self.db.add(entry)

    async def send(
        self,
        peer: TypeInputPeer,
        items: list[dict[str, Any]],
        text: str,
        entities: list[Any],
        *,
        silent: bool = False,
        comment_to: int | None = None,
    ) -> Message:
        """Send media post; returns the first message (album: the one carrying the caption)."""
        files = await self._load(items)
        for attempt in (1, 2):
            inputs = await self._inputs(files, use_cache=attempt == 1)
            try:
                result = await self._send_files(peer, files, inputs, text, entities, silent, comment_to)
                break
            except STALE_REFERENCE_ERRORS:
                if attempt == 2:
                    raise
        messages = result if isinstance(result, list) else [result]
        await self._store_cache(files, messages)
        return messages[0]

    async def _send_files(
        self,
        peer: TypeInputPeer,
        files: list[MediaFile],
        inputs: list[Any],
        text: str,
        entities: list[Any],
        silent: bool,
        comment_to: int | None,
    ) -> Message | list[Message]:
        common: dict[str, Any] = {"silent": silent, "comment_to": comment_to}
        if len(files) == 1:
            f = files[0]
            return await self.client.send_file(
                peer,
                inputs[0],
                caption=text,
                formatting_entities=entities,
                force_document=f.kind == "document",
                supports_streaming=f.kind == "video",
                **common,
            )
        captions, formatting = album_captions(text, entities, len(files))
        return await self.client.send_file(
            peer,
            inputs,
            caption=captions,
            formatting_entities=formatting,
            force_document=all(f.kind == "document" for f in files),
            supports_streaming=True,
            **common,
        )
