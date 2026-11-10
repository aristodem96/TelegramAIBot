"""Auto-replies (ADR-038): templates the user keeps here and picks in a campaign, and the journal of answered people."""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query, Response
from sqlalchemy import func, select

from app.api.deps import CurrentUser, Db, Paging
from app.api.naming import account_name
from app.models import AutoReply, AutoReplyTemplate, Campaign, TgAccount
from app.models.enums import AutoReplyStatus
from app.schemas.auto_replies import AutoReplyOut, AutoReplyTemplateIn, AutoReplyTemplateOut, AutoReplyTemplateUpdate
from app.schemas.common import Page
from app.services.auto_reply import templates as service

router = APIRouter(prefix="/auto-replies", tags=["auto-replies"])


async def _outs(db: Db, templates: list[AutoReplyTemplate]) -> list[AutoReplyTemplateOut]:
    ids = [t.id for t in templates]
    used = dict(
        (
            await db.execute(
                select(Campaign.auto_reply_template_id, func.count())
                .where(Campaign.auto_reply_template_id.in_(ids))
                .group_by(Campaign.auto_reply_template_id)
            )
        ).all()
    ) if ids else {}  # fmt: skip
    since = datetime.now(UTC) - timedelta(days=1)
    recent = dict(
        (
            await db.execute(
                select(AutoReply.template_id, func.count())
                .where(AutoReply.template_id.in_(ids), AutoReply.status == AutoReplyStatus.SENT,
                       AutoReply.created_at >= since)  # fmt: skip
                .group_by(AutoReply.template_id)
            )
        ).all()
    ) if ids else {}  # fmt: skip
    return [
        AutoReplyTemplateOut(
            id=t.id,
            name=t.name,
            mode=t.mode,
            post_ids=list(t.post_ids or []),
            instruction=t.instruction,
            about=t.about,
            delay_min_seconds=t.delay_min_seconds,
            delay_max_seconds=t.delay_max_seconds,
            skip_contacts=t.skip_contacts,
            campaigns=used.get(t.id, 0),
            replies_24h=recent.get(t.id, 0),
            created_at=t.created_at,
        )
        for t in templates
    ]


@router.get("/templates")
async def list_auto_reply_templates(user: CurrentUser, db: Db) -> list[AutoReplyTemplateOut]:
    rows = await db.scalars(
        select(AutoReplyTemplate).where(AutoReplyTemplate.user_id == user.id).order_by(AutoReplyTemplate.id.desc())
    )
    return await _outs(db, list(rows))


@router.post("/templates", status_code=201)
async def create_auto_reply_template(body: AutoReplyTemplateIn, user: CurrentUser, db: Db) -> AutoReplyTemplateOut:
    """A text template needs posts (`POSTS_REQUIRED`), an AI one an instruction (`INSTRUCTION_REQUIRED`)."""
    template = await service.create(db, user.id, body.model_dump())
    await db.commit()
    await db.refresh(template)
    return (await _outs(db, [template]))[0]


@router.patch("/templates/{template_id}")
async def update_auto_reply_template(
    template_id: int, body: AutoReplyTemplateUpdate, user: CurrentUser, db: Db
) -> AutoReplyTemplateOut:
    template = await service.owned(db, user.id, template_id)
    await service.apply(db, template, {f: getattr(body, f) for f in body.model_fields_set})
    await db.commit()
    await db.refresh(template)
    return (await _outs(db, [template]))[0]


@router.delete("/templates/{template_id}", status_code=204)
async def delete_auto_reply_template(template_id: int, user: CurrentUser, db: Db) -> Response:
    """Campaigns that used it stop answering; the journal stays."""
    await db.delete(await service.owned(db, user.id, template_id))
    await db.commit()
    return Response(status_code=204)


@router.get("/log")
async def auto_reply_log(
    user: CurrentUser,
    db: Db,
    paging: Paging,
    account_id: Annotated[int | None, Query()] = None,
    status: Annotated[AutoReplyStatus | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=100, description="Name, @username or text")] = None,
) -> Page[AutoReplyOut]:
    """People the accounts answered, newest first."""
    where = [AutoReply.user_id == user.id]
    if account_id is not None:
        where.append(AutoReply.account_id == account_id)
    if status is not None:
        where.append(AutoReply.status == status)
    if q and q.strip():
        like = f"%{q.strip().lstrip('@')}%"
        where.append(
            AutoReply.peer_name.ilike(like) | AutoReply.peer_username.ilike(like) | AutoReply.incoming_text.ilike(like)
        )
    total = await db.scalar(select(func.count()).select_from(AutoReply).where(*where)) or 0
    rows = (
        await db.execute(
            select(AutoReply, TgAccount, AutoReplyTemplate.name, Campaign.name)
            .outerjoin(TgAccount, TgAccount.id == AutoReply.account_id)
            .outerjoin(AutoReplyTemplate, AutoReplyTemplate.id == AutoReply.template_id)
            .outerjoin(Campaign, Campaign.id == AutoReply.campaign_id)
            .where(*where)
            .order_by(AutoReply.created_at.desc(), AutoReply.id.desc())
            .limit(paging.limit)
            .offset(paging.offset)
        )
    ).all()
    items = [
        AutoReplyOut(
            id=r.id,
            account_id=r.account_id,
            account_name=account_name(a) if a else None,
            template_id=r.template_id,
            template_name=template_name,
            campaign_id=r.campaign_id,
            campaign_name=campaign_name,
            peer_tg_id=str(r.peer_tg_id),
            peer_name=r.peer_name,
            peer_username=r.peer_username,
            incoming_text=r.incoming_text,
            reply_text=r.reply_text,
            status=r.status,
            error_code=r.error_code,
            created_at=r.created_at,
        )
        for r, a, template_name, campaign_name in rows
    ]
    return Page(items=items, total=total, limit=paging.limit, offset=paging.offset)
