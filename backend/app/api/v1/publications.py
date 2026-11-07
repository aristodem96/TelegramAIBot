from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import func, or_, select

from app.api.deps import CurrentUser, Db, Paging, get_owned_or_404
from app.api.naming import account_name
from app.models import Campaign, Chat, Post, Publication, TgAccount
from app.models.enums import ChatType, PublicationStatus
from app.schemas.common import Page
from app.schemas.posts import PublicationOut
from app.schemas.publications import (
    ErrorCount,
    PublicationCount,
    PublicationRowOut,
    PublicationSummaryOut,
    RetryRequest,
    RetryResult,
    RetrySkipped,
)
from app.services.posting.publications import RETRYABLE_STATUSES, PublicationError, retry_publication

router = APIRouter(prefix="/publications", tags=["publications"])

PREVIEW_CHARS = 140


def message_url(chat: Chat, message_id: int | None, comment_to: int | None) -> str | None:
    """t.me link to a sent message. Public chats use the @username, private supergroups / channels `t.me/c/<id>`; basic
    groups have no links. A comment is addressed through the channel post it answers: `…/<post>?comment=<message>`."""
    if message_id is None:
        return None
    if chat.username:
        base = f"https://t.me/{chat.username}"
    elif chat.tg_chat_id <= -1_000_000_000_000:  # marked id of a channel / supergroup: -100<id>
        base = f"https://t.me/c/{-chat.tg_chat_id - 1_000_000_000_000}"
    else:
        return None
    if comment_to is not None and chat.type == ChatType.CHANNEL:
        return f"{base}/{comment_to}?comment={message_id}"
    return f"{base}/{message_id}"


def _filters(
    user_id: int,
    campaign_id: list[int] | None,
    account_id: list[int] | None,
    chat_id: int | None,
    post_id: int | None,
    date_from: datetime | None,
    date_to: datetime | None,
    q: str | None,
    premium: bool | None = None,
) -> list:
    """Conditions shared by the list and the summary. Time is `scheduled_at`: it is set for every row (the planned or
    retry time), unlike `sent_at`."""
    where = [Publication.user_id == user_id]
    if campaign_id:
        where.append(Publication.campaign_id.in_(campaign_id))
    if account_id:
        where.append(Publication.account_id.in_(account_id))
    if chat_id is not None:
        where.append(Publication.chat_id == chat_id)
    if post_id is not None:
        where.append(Publication.post_id == post_id)
    if date_from is not None:
        where.append(Publication.scheduled_at >= date_from)
    if date_to is not None:
        where.append(Publication.scheduled_at < date_to)
    if premium is not None:
        where.append(TgAccount.is_premium.is_(premium))  # every query that uses these conditions joins TgAccount
    if q and q.strip():
        needle = q.strip().lower()
        where.append(
            or_(
                func.lower(Chat.title).contains(needle, autoescape=True),
                func.lower(func.coalesce(Chat.username, "")).contains(needle, autoescape=True),
            )
        )
    return where


CampaignIds = Annotated[list[int] | None, Query(description="Only sends of these campaigns")]
AccountIds = Annotated[list[int] | None, Query(description="Only sends from these accounts")]
DateFrom = Annotated[datetime | None, Query(description="Planned / retry time from (inclusive, with time zone)")]
DateTo = Annotated[datetime | None, Query(description="Planned / retry time to (exclusive, with time zone)")]
Search = Annotated[str | None, Query(max_length=64, description="Search in the chat title and @username")]
PremiumOnly = Annotated[bool | None, Query(description="Only sends from Premium (true) or regular (false) accounts")]


@router.get("")
async def list_publications(
    user: CurrentUser,
    db: Db,
    paging: Paging,
    campaign_id: CampaignIds = None,
    account_id: AccountIds = None,
    chat_id: Annotated[int | None, Query(description="Only sends to this chat")] = None,
    post_id: Annotated[int | None, Query(description="Only sends of this post")] = None,
    status: Annotated[list[PublicationStatus] | None, Query()] = None,
    error_code: Annotated[str | None, Query(max_length=64)] = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    q: Search = None,
    premium: PremiumOnly = None,
) -> Page[PublicationRowOut]:
    """History of sends, newest first. Failed and skipped rows carry the error code and text the panel explains."""
    where = _filters(user.id, campaign_id, account_id, chat_id, post_id, date_from, date_to, q, premium)
    if status:
        where.append(Publication.status.in_(status))
    if error_code:
        where.append(Publication.error_code == error_code)
    joins = (
        select(Publication, Chat, TgAccount, Post, Campaign.name)
        .join(Chat, Chat.id == Publication.chat_id)
        .join(TgAccount, TgAccount.id == Publication.account_id)
        .join(Post, Post.id == Publication.post_id)
        .outerjoin(Campaign, Campaign.id == Publication.campaign_id)
        .where(*where)
    )
    total = (
        await db.scalar(
            select(func.count())
            .select_from(Publication)
            .join(Chat, Chat.id == Publication.chat_id)
            .join(TgAccount, TgAccount.id == Publication.account_id)
            .where(*where)
        )
        or 0
    )
    rows = (
        await db.execute(
            joins.order_by(Publication.scheduled_at.desc(), Publication.id.desc())
            .limit(paging.limit)
            .offset(paging.offset)
        )
    ).all()
    items = [
        PublicationRowOut(
            id=pub.id,
            status=pub.status,
            scheduled_at=pub.scheduled_at,
            sent_at=pub.sent_at,
            attempts=pub.attempts,
            error_code=pub.error_code,
            error_text=pub.error_text,
            campaign_id=pub.campaign_id,
            campaign_name=campaign_name,
            account_id=account.id,
            account_name=account_name(account),
            chat_id=chat.id,
            chat_title=chat.title,
            chat_type=chat.type,
            chat_username=chat.username,
            post_id=post.id,
            post_title=post.title,
            post_preview=(post.text or "")[:PREVIEW_CHARS],
            is_comment=pub.reply_to_post_id is not None,
            tg_message_id=pub.tg_message_id,
            message_url=message_url(chat, pub.tg_message_id, pub.reply_to_post_id),
            can_retry=pub.status in RETRYABLE_STATUSES,
        )
        for pub, chat, account, post, campaign_name in rows
    ]
    return Page[PublicationRowOut](items=items, total=total, limit=paging.limit, offset=paging.offset)


@router.get("/summary")
async def publications_summary(
    user: CurrentUser,
    db: Db,
    campaign_id: CampaignIds = None,
    account_id: AccountIds = None,
    chat_id: Annotated[int | None, Query()] = None,
    post_id: Annotated[int | None, Query()] = None,
    status: Annotated[list[PublicationStatus] | None, Query(description="Narrows the error list only")] = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    q: Search = None,
    premium: PremiumOnly = None,
) -> PublicationSummaryOut:
    """Counts per status and the error codes seen, for the filters above (status chips and the error filter)."""
    where = _filters(user.id, campaign_id, account_id, chat_id, post_id, date_from, date_to, q, premium)
    base = (
        select(Publication.status, func.count())
        .join(Chat, Chat.id == Publication.chat_id)
        .join(TgAccount, TgAccount.id == Publication.account_id)
        .where(*where)
    )
    counts = {s: n for s, n in (await db.execute(base.group_by(Publication.status))).all()}
    errors_where = [*where, Publication.error_code.is_not(None)]
    if status:
        errors_where.append(Publication.status.in_(status))
    errors = (
        await db.execute(
            select(Publication.error_code, func.count().label("n"))
            .join(Chat, Chat.id == Publication.chat_id)
            .join(TgAccount, TgAccount.id == Publication.account_id)
            .where(*errors_where)
            .group_by(Publication.error_code)
            .order_by(func.count().desc(), Publication.error_code)
            .limit(50)
        )
    ).all()
    return PublicationSummaryOut(
        by_status=[PublicationCount(status=s, count=counts.get(s, 0)) for s in PublicationStatus],
        errors=[ErrorCount(code=code, count=n) for code, n in errors],
    )


@router.post("/retry")
async def retry_publications(body: RetryRequest, user: CurrentUser, db: Db) -> RetryResult:
    """Queue failed / skipped sends again (same account, chat and post). Sends that cannot be retried are listed in
    `skipped` with the reason; the rest go out with the worker's next tick."""
    ids = list(dict.fromkeys(body.ids))
    own = {
        p.id: p
        for p in await db.scalars(select(Publication).where(Publication.user_id == user.id, Publication.id.in_(ids)))
    }
    result = RetryResult(done=[], skipped=[])
    for pub_id in ids:
        pub = own.get(pub_id)
        if pub is None:
            result.skipped.append(RetrySkipped(id=pub_id, code="NOT_FOUND"))
            continue
        try:
            await retry_publication(db, pub)
        except PublicationError as exc:
            result.skipped.append(RetrySkipped(id=pub_id, code=exc.code))
        else:
            result.done.append(pub_id)
    await db.commit()
    return result


@router.get("/{publication_id}")
async def get_publication(publication_id: int, user: CurrentUser, db: Db) -> PublicationOut:
    """One publication (a test send, a campaign send): its status and, if it failed, the error code."""
    return PublicationOut.model_validate(await get_owned_or_404(db, Publication, publication_id, user.id))
