"""Creating, editing and deleting posts (the panel editor). Callers commit.

A post is stored as plain text + Telegram entities (ADR-008); the editor sends Telegram-HTML, `parse_html` converts it.
"""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Campaign, CampaignPost, MediaFile, Post, Publication
from app.models.enums import CampaignStatus, PostSource, PublicationStatus
from app.services.errors import ServiceError
from app.services.media.storage import post_media_item
from app.services.moderation.stopwords import ensure_clean
from app.services.posting.formatting import has_custom_emoji, parse_html

_TITLE_MAX = 255


class PostError(ServiceError):
    code = "POST_ERROR"


async def media_items(db: AsyncSession, user_id: int, media_ids: Sequence[int]) -> list[dict[str, Any]]:
    """`Post.media` entries for the user's media files, in the given order (duplicates dropped)."""
    ids = list(dict.fromkeys(media_ids))
    if not ids:
        return []
    found = {
        m.id: m for m in await db.scalars(select(MediaFile).where(MediaFile.id.in_(ids), MediaFile.user_id == user_id))
    }
    missing = [i for i in ids if i not in found]
    if missing:
        raise PostError("Media file not found", code="MEDIA_NOT_FOUND", kind="not_found", params={"ids": missing})
    return [post_media_item(found[i]) for i in ids]


def _title(value: str | None) -> str | None:
    value = (value or "").strip()
    if len(value) > _TITLE_MAX:
        raise PostError("Title is too long", code="TITLE_TOO_LONG", params={"max": _TITLE_MAX})
    return value or None


async def create_post(
    db: AsyncSession,
    user_id: int,
    html: str,
    *,
    title: str | None = None,
    media_ids: Sequence[int] = (),
    premium_fallback: bool = False,
    source: PostSource = PostSource.EDITOR,
) -> Post:
    """Raises FormatError for broken HTML. Validation against an account / limits is `validate_post`'s job."""
    parsed = parse_html(html)
    await ensure_clean(db, parsed.text, parsed.entities)
    media = await media_items(db, user_id, media_ids)
    if not parsed.text.strip() and not media:
        raise PostError("A post needs text or media", code="POST_EMPTY")
    post = Post(
        user_id=user_id,
        title=_title(title),
        text=parsed.text,
        entities=parsed.entities,
        media=media,
        has_premium_content=has_custom_emoji(parsed.entities),
        premium_fallback=premium_fallback,
        source=source,
    )
    db.add(post)
    await db.flush()
    return post


async def update_post(
    db: AsyncSession,
    post: Post,
    *,
    html: str | None = None,
    title: str | None = ...,  # type: ignore[assignment]  # Ellipsis = unchanged, None = clear the title
    media_ids: Sequence[int] | None = None,
    premium_fallback: bool | None = None,
) -> Post:
    """Change the given parts of a post; what is not given stays. A blocked post cannot be edited."""
    if post.is_blocked:
        raise PostError("The post is blocked by moderation", code="POST_BLOCKED", kind="conflict")
    if html is not None:
        parsed = parse_html(html)
        await ensure_clean(db, parsed.text, parsed.entities)
        post.text, post.entities = parsed.text, parsed.entities
        post.has_premium_content = has_custom_emoji(parsed.entities)
    if title is not ...:
        post.title = _title(title)
    if media_ids is not None:
        post.media = await media_items(db, post.user_id, media_ids)
    if premium_fallback is not None:
        post.premium_fallback = premium_fallback
    if not post.text.strip() and not post.media:
        raise PostError("A post needs text or media", code="POST_EMPTY")
    await db.flush()
    return post


async def delete_post(db: AsyncSession, post: Post, *, with_history: bool = False) -> None:
    """Delete a post. Refused while an active / paused campaign uses it or sends of it are queued.
    A post with publication history is deleted only with `with_history` (the history of that post goes with it)."""
    in_use = await db.scalar(
        select(func.count())
        .select_from(CampaignPost)
        .join(Campaign, Campaign.id == CampaignPost.campaign_id)
        .where(CampaignPost.post_id == post.id, Campaign.status.in_([CampaignStatus.ACTIVE, CampaignStatus.PAUSED]))
    )
    if in_use:
        raise PostError("The post is used by a running campaign", code="POST_IN_USE", kind="conflict")
    queued = await db.scalar(
        select(func.count())
        .select_from(Publication)
        .where(
            Publication.post_id == post.id,
            Publication.status.in_([PublicationStatus.PENDING, PublicationStatus.RETRY]),
        )
    )
    if queued:
        raise PostError("The post has queued publications", code="POST_IN_USE", kind="conflict")
    if not with_history:
        history = await db.scalar(select(func.count()).select_from(Publication).where(Publication.post_id == post.id))
        if history:
            raise PostError(
                "The post has publication history", code="POST_HAS_HISTORY", kind="conflict", params={"count": history}
            )
    await db.delete(post)
    await db.flush()
