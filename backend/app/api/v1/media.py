import secrets
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select

from app.api.deps import CurrentUser, Db, Paging, get_owned_or_404
from app.api.errors import NotFound
from app.core.config import get_settings
from app.models import MediaFile
from app.schemas.common import Page
from app.schemas.media import MediaKind, MediaOut, UploadFailure, UploadResult
from app.services.media import library
from app.services.media.storage import MediaError, path_for, root, save_media_path

router = APIRouter(prefix="/media", tags=["media"])

_CHUNK = 1024 * 1024
# Only images are shown inline; everything else is a download, so an uploaded .html can never run on our origin.
_INLINE_KINDS = {"photo", "animation"}


def _out(media: MediaFile, used: int = 0) -> MediaOut:
    return MediaOut.model_validate(
        {**{k: getattr(media, k) for k in MediaOut.model_fields if k != "used_in_posts"}, "used_in_posts": used}
    )


async def _stream_to_disk(upload: UploadFile, limit: int) -> Path | None:
    """Copy the upload next to the storage (same disk: the final move is cheap). None = over the limit."""
    tmp = root() / ".uploads" / f"{secrets.token_hex(8)}.part"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    try:
        with tmp.open("wb") as out:
            while chunk := await upload.read(_CHUNK):
                size += len(chunk)
                if size > limit:
                    tmp.unlink(missing_ok=True)
                    return None
                out.write(chunk)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


@router.post("", status_code=201)
async def upload_media(
    user: CurrentUser,
    db: Db,
    files: Annotated[list[UploadFile], File(description="Photos, videos, documents, audio, GIF")],
    as_document: Annotated[bool, Form(description="Send images and videos as files, without compression")] = False,
) -> UploadResult:
    """Stores files in the library. The same content uploaded twice is stored once."""
    limit = get_settings().media_upload_max_mb * 1024 * 1024
    result = UploadResult(items=[], failed=[])
    for upload in files:
        name = Path(upload.filename or "file").name or "file"
        tmp = await _stream_to_disk(upload, limit)
        if tmp is None:
            max_mb = get_settings().media_upload_max_mb
            result.failed.append(UploadFailure(filename=name, code="UPLOAD_TOO_BIG", params={"max_mb": max_mb}))
            continue
        try:
            media = await save_media_path(db, user.id, name, tmp, as_document=as_document, mime=upload.content_type)
        except MediaError:
            tmp.unlink(missing_ok=True)
            result.failed.append(UploadFailure(filename=name, code="EMPTY_FILE"))
            continue
        result.items.append(_out(media))
    await db.commit()
    return result


@router.get("")
async def list_media(
    user: CurrentUser,
    db: Db,
    paging: Paging,
    kind: Annotated[list[MediaKind] | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=100, description="Search in the file name")] = None,
) -> Page[MediaOut]:
    where = [MediaFile.user_id == user.id]
    if kind:
        where.append(MediaFile.kind.in_(kind))
    if q and q.strip():
        where.append(func.lower(MediaFile.filename).contains(q.strip().lower(), autoescape=True))
    total = await db.scalar(select(func.count()).select_from(MediaFile).where(*where)) or 0
    rows = list(
        await db.scalars(
            select(MediaFile).where(*where).order_by(MediaFile.id.desc()).limit(paging.limit).offset(paging.offset)
        )
    )
    used = await library.usage_counts(db, user.id)
    return Page[MediaOut](
        items=[_out(m, used[m.id]) for m in rows], total=total, limit=paging.limit, offset=paging.offset
    )


@router.get("/{media_id}")
async def get_media(media_id: int, user: CurrentUser, db: Db) -> MediaOut:
    media = await get_owned_or_404(db, MediaFile, media_id, user.id)
    return _out(media, (await library.usage_counts(db, user.id))[media.id])


@router.get("/{media_id}/file", response_class=FileResponse)
async def get_media_file(media_id: int, user: CurrentUser, db: Db) -> FileResponse:
    """The file itself (the panel shows photos as previews)."""
    media = await get_owned_or_404(db, MediaFile, media_id, user.id)
    path = path_for(media)
    if not path.is_file():
        raise NotFound("File")
    inline = media.kind in _INLINE_KINDS and media.mime_type.startswith("image/")
    return FileResponse(
        path,
        media_type=media.mime_type if inline else "application/octet-stream",
        filename=media.filename,
        content_disposition_type="inline" if inline else "attachment",
        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox"},
    )


@router.delete("/{media_id}", status_code=204)
async def delete_media(media_id: int, user: CurrentUser, db: Db) -> None:
    """Removes a file nobody uses; 409 `MEDIA_IN_USE` while a post (or a pending avatar) contains it."""
    media = await get_owned_or_404(db, MediaFile, media_id, user.id)
    path = await library.delete_media(db, media)
    await db.commit()
    path.unlink(missing_ok=True)
