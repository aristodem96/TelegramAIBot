from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Text, cast, func, or_, select

from app.api.deps import CurrentUser, Db, Paging, get_owned_or_404, get_throttle
from app.api.errors import ApiError, NotFound
from app.api.queue import Queue, get_queue
from app.models import AccountChat, Chat, Post, Publication, TgAccount
from app.models.enums import AccountStatus, PostSource, PublicationStatus
from app.schemas.common import Page
from app.schemas.posts import (
    CheckIn,
    CheckOut,
    DraftIn,
    DraftReport,
    EmojiOut,
    IssueOut,
    PostCreate,
    PostDetailOut,
    PostOut,
    PostUpdate,
    PublicationOut,
    SendIn,
    ValidationOut,
    entities_out,
)
from app.services.ai.emoji import user_premium_emoji
from app.services.auth import Throttle
from app.services.moderation.stopwords import STOP_WORD, find_in_content
from app.services.posting import posts as post_service
from app.services.posting.formatting import FormatError, has_custom_emoji, parse_html, to_html, utf16_len
from app.services.posting.posts import PostError, media_items
from app.services.posting.publications import publication_job_id
from app.services.posting.validator import RETRYABLE_CODES, ValidationResult, preflight, validate_post

router = APIRouter(prefix="/posts", tags=["posts"])

SENDS_PER_HOUR = 60  # test sends go to real groups: keep a typo in a script from flooding them
PREVIEW_CHARS = 200


def _out(post: Post) -> PostOut:
    return PostOut.model_validate(
        {
            **{k: getattr(post, k) for k in PostOut.model_fields if hasattr(post, k)},
            "text_preview": post.text[:PREVIEW_CHARS],
            "text_length": utf16_len(post.text),
        }
    )


def _detail(post: Post) -> PostDetailOut:
    return PostDetailOut.model_validate(
        {
            **_out(post).model_dump(),
            "html": to_html(post.text, post.entities),
            "text": post.text,
            "entities": entities_out(post.entities),
        }
    )


def _validation_out(result: ValidationResult) -> ValidationOut:
    return ValidationOut(
        ok=result.ok,
        issues=[IssueOut(level=i.level, code=i.code, message=i.message, params=i.params) for i in result.issues],
    )


# ---- not tied to one post (static paths first) ----


@router.get("")
async def list_posts(
    user: CurrentUser,
    db: Db,
    paging: Paging,
    q: Annotated[str | None, Query(max_length=100, description="Search in the title and the text")] = None,
    source: Annotated[PostSource | None, Query()] = None,
    has_media: Annotated[bool | None, Query()] = None,
    premium: Annotated[bool | None, Query(description="Contains Premium emoji")] = None,
) -> Page[PostOut]:
    """The user's own posts, newest first. Posts generated for a campaign (they await review there) are left out."""
    where = [Post.user_id == user.id, Post.campaign_id.is_(None)]
    if q and q.strip():
        needle = q.strip().lower()
        where.append(
            or_(
                func.lower(func.coalesce(Post.title, "")).contains(needle, autoescape=True),
                func.lower(Post.text).contains(needle, autoescape=True),
            )
        )
    if source is not None:
        where.append(Post.source == source)
    if premium is not None:
        where.append(Post.has_premium_content.is_(premium))
    total_stmt = select(func.count()).select_from(Post).where(*where)
    rows_stmt = select(Post).where(*where).order_by(Post.id.desc())
    if has_media is not None:
        # JSON arrays: an empty one is '[]'. Filtering in Python would break paging, so compare the serialised value.
        empty = cast(Post.media, Text) == "[]"
        cond = ~empty if has_media else empty
        total_stmt, rows_stmt = total_stmt.where(cond), rows_stmt.where(cond)
    total = await db.scalar(total_stmt) or 0
    rows = await db.scalars(rows_stmt.limit(paging.limit).offset(paging.offset))
    return Page[PostOut](items=[_out(p) for p in rows], total=total, limit=paging.limit, offset=paging.offset)


@router.post("/validate")
async def validate_draft(body: DraftIn, user: CurrentUser, db: Db) -> DraftReport:
    """Checks text that is not saved yet, for an account without Premium and with it. Broken HTML is not an HTTP error
    here (the editor calls this while the user types): it comes back in `format_errors`."""
    try:
        parsed = parse_html(body.html)
    except FormatError as exc:
        return DraftReport(
            format_errors=exc.errors,
            text="",
            entities=[],
            length=0,
            has_premium_content=False,
            regular=None,
            premium=None,
        )
    media = await media_items(db, user.id, body.media_ids)
    kwargs = {"premium_fallback": body.premium_fallback}
    regular = validate_post(parsed.text, parsed.entities, media, is_premium=False, **kwargs)
    premium = validate_post(parsed.text, parsed.entities, media, is_premium=True, **kwargs)
    hit = await find_in_content(db, parsed.text, parsed.entities)
    if hit is not None:  # a stop word fails the check for any sender (ADR-027)
        for result in (regular, premium):
            result.error(STOP_WORD, "The text contains a forbidden word or link", word=hit.pattern, kind=hit.kind.value)
    return DraftReport(
        format_errors=[],
        text=parsed.text,
        entities=entities_out(parsed.entities),
        length=utf16_len(parsed.text),
        has_premium_content=has_custom_emoji(parsed.entities),
        regular=_validation_out(regular),
        premium=_validation_out(premium),
    )


@router.get("/emoji")
async def list_emoji(user: CurrentUser, db: Db) -> list[EmojiOut]:
    """Premium emoji from the user's own posts (a custom emoji is an id nobody can guess), most used first."""
    found = await user_premium_emoji(db, user.id)
    return [EmojiOut(document_id=str(doc_id), char=char) for doc_id, char in found.items()]


@router.post("", status_code=201)
async def create_post(body: PostCreate, user: CurrentUser, db: Db) -> PostDetailOut:
    post = await post_service.create_post(
        db,
        user.id,
        body.html,
        title=body.title,
        media_ids=body.media_ids,
        premium_fallback=body.premium_fallback,
        source=PostSource(body.source),
    )
    await db.commit()
    return _detail(post)


# ---- one post ----


@router.get("/{post_id}")
async def get_post(post_id: int, user: CurrentUser, db: Db) -> PostDetailOut:
    return _detail(await get_owned_or_404(db, Post, post_id, user.id))


@router.patch("/{post_id}")
async def update_post(post_id: int, body: PostUpdate, user: CurrentUser, db: Db) -> PostDetailOut:
    post = await get_owned_or_404(db, Post, post_id, user.id)
    changes: dict[str, Any] = {k: getattr(body, k) for k in body.model_fields_set}
    await post_service.update_post(db, post, **changes)
    await db.commit()
    await db.refresh(post)  # `updated_at` is set by the database
    return _detail(post)


@router.delete("/{post_id}", status_code=204)
async def delete_post(
    post_id: int,
    user: CurrentUser,
    db: Db,
    with_history: Annotated[bool, Query(description="Also delete the publication history of this post")] = False,
) -> None:
    """409 `POST_IN_USE` while a running campaign or a queued send uses the post; 409 `POST_HAS_HISTORY` when it was
    published and `with_history` is not set."""
    post = await get_owned_or_404(db, Post, post_id, user.id)
    await post_service.delete_post(db, post, with_history=with_history)
    await db.commit()


async def _target(db: Db, user_id: int, post_id: int, body: CheckIn) -> tuple[Post, TgAccount, Chat, AccountChat]:
    post = await get_owned_or_404(db, Post, post_id, user_id)
    account = await get_owned_or_404(db, TgAccount, body.account_id, user_id)
    row = (
        await db.execute(
            select(AccountChat, Chat)
            .join(Chat, Chat.id == AccountChat.chat_id)
            .where(AccountChat.account_id == account.id, AccountChat.chat_id == body.chat_id)
        )
    ).first()
    if row is None:
        raise NotFound("Chat")
    return post, account, row[1], row[0]


@router.post("/{post_id}/check")
async def check_post(post_id: int, body: CheckIn, user: CurrentUser, db: Db) -> CheckOut:
    """Pre-flight without sending: the post against the account (Premium, limits) and the group (membership, rights,
    links, media types, slow mode). Uses the data of the last chat sync."""
    post, account, chat, link = await _target(db, user.id, post_id, body)
    content = validate_post(
        post.text, post.entities, post.media, is_premium=account.is_premium, premium_fallback=post.premium_fallback
    )
    flight = preflight(account, link, chat, post.text, content.entities, post.media)
    errors = [*content.errors, *flight.errors]
    return CheckOut(
        ok=not errors,
        retryable=bool(errors) and not content.errors and all(e.code in RETRYABLE_CODES for e in flight.errors),
        content=_validation_out(content),
        preflight=_validation_out(flight),
    )


@router.post("/{post_id}/send", status_code=202)
async def send_post(
    post_id: int,
    body: SendIn,
    user: CurrentUser,
    db: Db,
    queue: Annotated[Queue, Depends(get_queue)],
    throttle: Annotated[Throttle, Depends(get_throttle)],
) -> PublicationOut:
    """Sends the post now, once, from the account to the group (a test send). The worker does it with the account's pace
    and the usual checks; follow the result in `GET /publications/{id}`."""
    post, account, _, _ = await _target(db, user.id, post_id, body)
    if post.is_blocked:
        raise PostError("The post is blocked by moderation", code="POST_BLOCKED", kind="conflict")
    if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        raise ApiError(409, "ACCOUNT_NOT_ACTIVE", "The account is not connected")
    key = f"throttle:post-send:{user.id}"
    await throttle.check(key, SENDS_PER_HOUR)
    await throttle.hit(key, 3600)
    pub = Publication(
        user_id=user.id,
        account_id=account.id,
        chat_id=body.chat_id,
        post_id=post.id,
        scheduled_at=datetime.now(UTC),
        status=PublicationStatus.PENDING,
    )
    db.add(pub)
    await db.commit()
    await queue.enqueue("publish", pub.id, account=pub.account_id, job_id=publication_job_id(pub))
    return PublicationOut.model_validate(pub)
