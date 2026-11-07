"""The user's media library: how files are used, and deleting them. Callers commit."""

from collections import Counter
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import MediaFile, Post, ProfileItem
from app.services.errors import ServiceError
from app.services.media.storage import path_for


class MediaInUse(ServiceError):
    code = "MEDIA_IN_USE"
    kind = "conflict"


async def usage_counts(db: AsyncSession, user_id: int) -> Counter[int]:
    """media id -> number of the user's posts that contain it."""
    counts: Counter[int] = Counter()
    for media in await db.scalars(select(Post.media).where(Post.user_id == user_id)):
        for media_id in {item.get("media_id") for item in media or []}:
            if media_id is not None:
                counts[int(media_id)] += 1
    return counts


async def delete_media(db: AsyncSession, media: MediaFile) -> Path:
    """Remove the row; returns the file to delete from disk after the caller's commit. Refused while a post or a pending
    profile avatar uses it (the post would lose its media silently)."""
    posts = (await usage_counts(db, media.user_id))[media.id]
    avatars = await db.scalar(
        select(func.count()).select_from(ProfileItem).where(ProfileItem.avatar_media_id == media.id)
    )
    if posts or avatars:
        raise MediaInUse("The file is used", params={"posts": posts, "avatars": avatars or 0})
    path = path_for(media)
    await db.delete(media)
    await db.flush()
    return path
