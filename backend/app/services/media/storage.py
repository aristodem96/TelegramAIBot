"""Media storage (local directory). Files are content-addressed per user, so re-uploading a file is free."""

import asyncio
import hashlib
import mimetypes
import shutil
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import MediaFile

AUDIO_EXT = {".mp3", ".m4a", ".ogg", ".oga", ".flac", ".wav", ".opus"}


class MediaError(Exception):
    pass


def detect_kind(filename: str, mime: str) -> str:
    """photo | video | animation | audio | document (how Telegram will show it)."""
    ext = Path(filename).suffix.lower()
    if mime == "image/gif":
        return "animation"
    if mime in ("image/jpeg", "image/png", "image/webp"):
        return "photo"
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("audio/") or ext in AUDIO_EXT:
        return "audio"
    return "document"


def root() -> Path:
    return Path(get_settings().media_root)


def path_for(media: MediaFile) -> Path:
    return root() / media.storage_key


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)


def _hash_file(src: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    with src.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return src.stat().st_size, digest.hexdigest()


async def _register(
    db: AsyncSession, user_id: int, filename: str, sha: str, size: int, mime: str | None, as_document: bool, place
) -> MediaFile:
    existing = await db.scalar(select(MediaFile).where(MediaFile.user_id == user_id, MediaFile.sha256 == sha))
    if existing is not None:
        return existing
    mime = mime or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    ext = Path(filename).suffix.lower()[:10] or (mimetypes.guess_extension(mime) or "")
    key = f"{user_id}/{sha[:2]}/{sha}{ext}"
    place(root() / key)
    media = MediaFile(
        user_id=user_id,
        kind="document" if as_document else detect_kind(filename, mime),
        filename=Path(filename).name[:255],
        mime_type=mime,
        size=size,
        sha256=sha,
        storage_key=key,
    )
    db.add(media)
    await db.flush()
    return media


async def save_media(
    db: AsyncSession, user_id: int, filename: str, data: bytes, as_document: bool = False, mime: str | None = None
) -> MediaFile:
    if not data:
        raise MediaError("Empty file")
    sha = hashlib.sha256(data).hexdigest()
    return await _register(db, user_id, filename, sha, len(data), mime, as_document, lambda dst: _write(dst, data))


async def save_media_path(
    db: AsyncSession, user_id: int, filename: str, src: Path, as_document: bool = False, mime: str | None = None
) -> MediaFile:
    """Store a file that is already on disk (e.g. downloaded from Telegram) without loading it into memory.
    The source file is moved into storage (or deleted if the same content already exists)."""
    size, sha = await asyncio.to_thread(_hash_file, src)
    if size == 0:
        raise MediaError("Empty file")

    def place(dst: Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), dst)

    media = await _register(db, user_id, filename, sha, size, mime, as_document, place)
    await asyncio.to_thread(src.unlink, missing_ok=True)
    return media


def post_media_item(media: MediaFile) -> dict[str, Any]:
    """Entry stored in Post.media (validator uses type/size, publisher uses media_id)."""
    return {"media_id": media.id, "type": media.kind, "size": media.size, "filename": media.filename}
