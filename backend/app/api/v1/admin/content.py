"""Content of all users for the moderators: posts (block), campaigns (stop) and sends with their text. The texts of
AI generations are not stored (only the tokens in `ai_usage`): an AI post is visible once it is saved as a post."""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.api.deps import Admin, Db, Paging, client_ip
from app.api.errors import NotFound
from app.api.naming import account_name
from app.api.v1.admin.common import audit_of, emails, grouped
from app.api.v1.publications import message_url
from app.models import (
    Campaign,
    CampaignPost,
    Chat,
    Post,
    Publication,
    TgAccount,
    User,
)
from app.models.enums import CampaignAiMode, CampaignStatus, PostSource, PublicationStatus, ScheduleType
from app.schemas.admin_moderation import (
    AdminCampaignAccount,
    AdminCampaignDetail,
    AdminCampaignPost,
    AdminCampaignRow,
    AdminCampaignTarget,
    AdminMedia,
    AdminPostCampaign,
    AdminPostDetail,
    AdminPostRow,
    AdminPublicationRow,
    ReasonIn,
    StoppedCampaignOut,
)
from app.schemas.common import Page
from app.services.admin import moderation as service
from app.services.posting.formatting import utf16_len

router = APIRouter(prefix="/content", tags=["admin"])

PREVIEW = 160
TEXT_MAX = 1000


def _like(text: str) -> str:
    return f"%{text.strip().replace('%', r'\%').replace('_', r'\_')}%"


def _owner_filter(owner: str | None) -> ColumnElement[bool] | None:
    """The owner by (part of) the e-mail or the user id; the query must join `User`."""
    if not owner or not owner.strip():
        return None
    conditions = [User.email.ilike(_like(owner))]
    if owner.strip().isdigit():
        conditions.append(User.id == int(owner.strip()))
    return or_(*conditions)


# ---- posts ----


async def _post(db: AsyncSession, post_id: int) -> Post:
    post = await db.get(Post, post_id)
    if post is None:
        raise NotFound("Post")
    return post


def _post_row(post: Post, owners: dict[int, str | None]) -> AdminPostRow:
    return AdminPostRow(
        id=post.id,
        user_id=post.user_id,
        owner_email=owners.get(post.user_id),
        title=post.title,
        text_preview=post.text[:PREVIEW],
        text_length=utf16_len(post.text),
        media_count=len(post.media or []),
        source=post.source,
        review_status=post.review_status,
        campaign_id=post.campaign_id,
        is_blocked=post.is_blocked,
        blocked_reason=post.blocked_reason,
        created_at=post.created_at,
    )


@router.get("/posts")
async def admin_list_posts(
    db: Db,
    paging: Paging,
    q: Annotated[str | None, Query(max_length=100, description="Part of the text or the title, or the post id")] = None,
    owner: Annotated[str | None, Query(max_length=100, description="E-mail of the owner (part) or user id")] = None,
    user_id: int | None = None,
    source: PostSource | None = None,
    blocked: bool | None = None,
    campaign_id: int | None = None,
    sort: Annotated[str, Query(pattern="^-?(id|created_at)$")] = "-id",
) -> Page[AdminPostRow]:
    """Posts of every user; `source=ai` shows the posts written by the AI."""
    where: list[ColumnElement[bool]] = []
    if q and q.strip():
        conditions = [Post.text.ilike(_like(q)), Post.title.ilike(_like(q))]
        if q.strip().isdigit():
            conditions.append(Post.id == int(q.strip()))
        where.append(or_(*conditions))
    if (flt := _owner_filter(owner)) is not None:
        where.append(flt)
    if user_id:
        where.append(Post.user_id == user_id)
    if source:
        where.append(Post.source == source)
    if blocked is not None:
        where.append(Post.is_blocked.is_(blocked))
    if campaign_id:
        where.append(Post.campaign_id == campaign_id)
    base = select(Post).join(User, User.id == Post.user_id).where(*where)
    total = await db.scalar(select(func.count()).select_from(base.with_only_columns(Post.id).subquery())) or 0
    column = Post.created_at if sort.lstrip("-") == "created_at" else Post.id
    order = column.desc() if sort.startswith("-") else column.asc()
    posts = list(await db.scalars(base.order_by(order, Post.id.desc()).limit(paging.limit).offset(paging.offset)))
    owners = await emails(db, {p.user_id for p in posts})
    return Page[AdminPostRow](
        items=[_post_row(p, owners) for p in posts], total=total, limit=paging.limit, offset=paging.offset
    )


async def _post_detail(db: AsyncSession, post_id: int) -> AdminPostDetail:
    post = await _post(db, post_id)
    row = _post_row(post, await emails(db, {post.user_id}))
    campaigns = (
        await db.execute(
            select(Campaign.id, Campaign.name, Campaign.status)
            .join(CampaignPost, CampaignPost.campaign_id == Campaign.id)
            .where(CampaignPost.post_id == post.id)
            .order_by(Campaign.id)
        )
    ).all()
    sent_count = (
        await db.scalar(select(func.count()).select_from(Publication).where(Publication.post_id == post.id)) or 0
    )
    return AdminPostDetail(
        **row.model_dump(),
        text=post.text,
        media=[
            AdminMedia(type=str(m.get("type", "")), filename=str(m.get("filename", "")), size=int(m.get("size", 0)))
            for m in post.media or []
        ],
        has_premium_content=post.has_premium_content,
        blocked_at=post.blocked_at,
        campaigns=[AdminPostCampaign(id=i, name=n, status=s) for i, n, s in campaigns],
        publications=sent_count,
        audit=await audit_of(db, "post", post.id),
    )


@router.get("/posts/{post_id}")
async def admin_get_post(post_id: int, db: Db) -> AdminPostDetail:
    return await _post_detail(db, post_id)


@router.post("/posts/{post_id}/block")
async def admin_block_post(post_id: int, body: ReasonIn, admin: Admin, db: Db, request: Request) -> AdminPostDetail:
    """The post cannot be edited or sent any more; the owner sees the reason."""
    await service.block_post(db, admin, await _post(db, post_id), body.reason.strip(), client_ip(request))
    await db.commit()
    return await _post_detail(db, post_id)


@router.post("/posts/{post_id}/unblock")
async def admin_unblock_post(post_id: int, admin: Admin, db: Db, request: Request) -> AdminPostDetail:
    await service.unblock_post(db, admin, await _post(db, post_id), client_ip(request))
    await db.commit()
    return await _post_detail(db, post_id)


# ---- campaigns ----


async def _campaign(db: AsyncSession, campaign_id: int) -> Campaign:
    campaign = await db.get(Campaign, campaign_id)
    if campaign is None:
        raise NotFound("Campaign")
    return campaign


async def _campaign_rows(db: AsyncSession, campaigns: list[Campaign]) -> list[AdminCampaignRow]:
    ids = [c.id for c in campaigns]
    week = datetime.now(UTC) - timedelta(days=7)
    owners = await emails(db, {c.user_id for c in campaigns})

    async def sends(status: PublicationStatus) -> dict[int, int]:
        return await grouped(
            db,
            select(Publication.campaign_id, func.count())
            .where(Publication.campaign_id.in_(ids), Publication.status == status, Publication.scheduled_at >= week)
            .group_by(Publication.campaign_id),
        )

    sent, failed = await sends(PublicationStatus.SENT), await sends(PublicationStatus.FAILED)
    return [
        AdminCampaignRow(
            id=c.id,
            user_id=c.user_id,
            owner_email=owners.get(c.user_id),
            name=c.name,
            status=c.status,
            target_mode=c.target_mode,
            schedule_type=c.schedule_type,
            ai_mode=c.ai_mode,
            next_run_at=c.next_run_at,
            last_run_at=c.last_run_at,
            targets=len(c.targets),
            accounts=len(c.accounts),
            posts=len(c.posts),
            sent_7d=sent.get(c.id, 0),
            failed_7d=failed.get(c.id, 0),
            created_at=c.created_at,
        )
        for c in campaigns
    ]


@router.get("/campaigns")
async def admin_list_campaigns(
    db: Db,
    paging: Paging,
    q: Annotated[str | None, Query(max_length=100, description="Part of the name or the campaign id")] = None,
    owner: Annotated[str | None, Query(max_length=100, description="E-mail of the owner (part) or user id")] = None,
    user_id: int | None = None,
    status: CampaignStatus | None = None,
    schedule_type: ScheduleType | None = None,
    ai: Annotated[bool | None, Query(description="Only campaigns that generate posts with the AI (true)")] = None,
    sort: Annotated[str, Query(pattern="^-?(id|created_at|next_run_at)$")] = "-id",
) -> Page[AdminCampaignRow]:
    where: list[ColumnElement[bool]] = []
    if q and q.strip():
        conditions = [Campaign.name.ilike(_like(q))]
        if q.strip().isdigit():
            conditions.append(Campaign.id == int(q.strip()))
        where.append(or_(*conditions))
    if (flt := _owner_filter(owner)) is not None:
        where.append(flt)
    if user_id:
        where.append(Campaign.user_id == user_id)
    if status:
        where.append(Campaign.status == status)
    if schedule_type:
        where.append(Campaign.schedule_type == schedule_type)
    if ai is not None:
        where.append((Campaign.ai_mode != CampaignAiMode.OFF) if ai else (Campaign.ai_mode == CampaignAiMode.OFF))
    base = select(Campaign).join(User, User.id == Campaign.user_id).where(*where)
    total = await db.scalar(select(func.count()).select_from(base.with_only_columns(Campaign.id).subquery())) or 0
    column = {"id": Campaign.id, "created_at": Campaign.created_at, "next_run_at": Campaign.next_run_at}[
        sort.lstrip("-")
    ]
    order = column.desc().nulls_last() if sort.startswith("-") else column.asc().nulls_last()
    campaigns = list(
        await db.scalars(base.order_by(order, Campaign.id.desc()).limit(paging.limit).offset(paging.offset))
    )
    return Page[AdminCampaignRow](
        items=await _campaign_rows(db, campaigns), total=total, limit=paging.limit, offset=paging.offset
    )


async def _campaign_detail(db: AsyncSession, campaign_id: int) -> AdminCampaignDetail:
    campaign = await _campaign(db, campaign_id)
    await db.refresh(campaign)  # the lists may have changed in this request
    row = (await _campaign_rows(db, [campaign]))[0]
    chats = {c.id: c for c in await db.scalars(select(Chat).where(Chat.id.in_([t.chat_id for t in campaign.targets])))}
    account_ids = {a.account_id for a in campaign.accounts} | {t.account_id for t in campaign.targets if t.account_id}
    accounts = {a.id: a for a in await db.scalars(select(TgAccount).where(TgAccount.id.in_(account_ids)))}
    posts = {p.id: p for p in await db.scalars(select(Post).where(Post.id.in_([cp.post_id for cp in campaign.posts])))}
    return AdminCampaignDetail(
        **row.model_dump(),
        sender_mode=campaign.sender_mode.value,
        interval_seconds=campaign.interval_seconds,
        cron=campaign.cron,
        run_at=campaign.run_at,
        starts_at=campaign.starts_at,
        ends_at=campaign.ends_at,
        timezone=campaign.timezone,
        last_run_result=campaign.last_run_result,
        targets_list=[
            AdminCampaignTarget(
                chat_id=t.chat_id,
                title=chats[t.chat_id].title,
                username=chats[t.chat_id].username,
                type=chats[t.chat_id].type,
                enabled=t.enabled,
                account_name=account_name(accounts[t.account_id]) if t.account_id in accounts else None,
            )
            for t in campaign.targets
            if t.chat_id in chats
        ],
        accounts_list=[
            AdminCampaignAccount(account_id=a.id, name=account_name(a), status=a.status)
            for ca in campaign.accounts
            if (a := accounts.get(ca.account_id))
        ],
        posts_list=[
            AdminCampaignPost(post_id=p.id, title=p.title, text_preview=p.text[:PREVIEW], is_blocked=p.is_blocked)
            for cp in campaign.posts
            if (p := posts.get(cp.post_id))
        ],
        audit=await audit_of(db, "campaign", campaign.id),
    )


@router.get("/campaigns/{campaign_id}")
async def admin_get_campaign(campaign_id: int, db: Db) -> AdminCampaignDetail:
    """Where, from whom, what and when; the results of the last run."""
    return await _campaign_detail(db, campaign_id)


@router.post("/campaigns/{campaign_id}/stop")
async def admin_stop_campaign(
    campaign_id: int, body: ReasonIn, admin: Admin, db: Db, request: Request
) -> StoppedCampaignOut:
    """Finish a running or paused campaign; queued sends are cancelled."""
    skipped = await service.stop_campaign_of_user(
        db, admin, await _campaign(db, campaign_id), body.reason.strip(), client_ip(request)
    )
    await db.commit()
    return StoppedCampaignOut(skipped=skipped)


# ---- sends ----


@router.get("/publications")
async def admin_list_publications(
    db: Db,
    paging: Paging,
    q: Annotated[str | None, Query(max_length=100, description="Part of the sent text or the chat title")] = None,
    owner: Annotated[str | None, Query(max_length=100, description="E-mail of the owner (part) or user id")] = None,
    user_id: int | None = None,
    account_id: int | None = None,
    campaign_id: int | None = None,
    post_id: int | None = None,
    chat_id: int | None = None,
    status: PublicationStatus | None = None,
    error_code: Annotated[str | None, Query(max_length=64)] = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> Page[AdminPublicationRow]:
    """Sends of every user with the text of the post (newest first). Time is the planned / retry time."""
    where: list[ColumnElement[bool]] = []
    if q and q.strip():
        where.append(or_(Post.text.ilike(_like(q)), Chat.title.ilike(_like(q)), Chat.username.ilike(_like(q))))
    if (flt := _owner_filter(owner)) is not None:
        where.append(flt)
    for column, value in (
        (Publication.user_id, user_id),
        (Publication.account_id, account_id),
        (Publication.campaign_id, campaign_id),
        (Publication.post_id, post_id),
        (Publication.chat_id, chat_id),
        (Publication.status, status),
        (Publication.error_code, error_code),
    ):
        if value:
            where.append(column == value)
    if date_from:
        where.append(Publication.scheduled_at >= date_from)
    if date_to:
        where.append(Publication.scheduled_at < date_to)
    base = (
        select(Publication, Post, Chat, TgAccount, User.email, Campaign.name)
        .join(Post, Post.id == Publication.post_id)
        .join(Chat, Chat.id == Publication.chat_id)
        .join(TgAccount, TgAccount.id == Publication.account_id)
        .join(User, User.id == Publication.user_id)
        .outerjoin(Campaign, Campaign.id == Publication.campaign_id)
        .where(*where)
    )
    total = await db.scalar(select(func.count()).select_from(base.with_only_columns(Publication.id).subquery())) or 0
    found = (
        await db.execute(
            base.order_by(Publication.scheduled_at.desc(), Publication.id.desc())
            .limit(paging.limit)
            .offset(paging.offset)
        )
    ).all()
    items = [
        AdminPublicationRow(
            id=pub.id,
            user_id=pub.user_id,
            owner_email=email,
            status=pub.status,
            scheduled_at=pub.scheduled_at,
            sent_at=pub.sent_at,
            error_code=pub.error_code,
            error_text=pub.error_text,
            campaign_id=pub.campaign_id,
            campaign_name=campaign_name,
            account_id=pub.account_id,
            account_name=account_name(account),
            chat_id=chat.id,
            chat_title=chat.title,
            post_id=post.id,
            text=post.text[:TEXT_MAX],
            is_comment=pub.reply_to_post_id is not None,
            message_url=message_url(chat, pub.tg_message_id, pub.reply_to_post_id),
        )
        for pub, post, chat, account, email, campaign_name in found
    ]
    return Page[AdminPublicationRow](items=items, total=total, limit=paging.limit, offset=paging.offset)
