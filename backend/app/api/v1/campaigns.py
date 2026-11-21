from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, false, func, or_, select
from sqlalchemy.orm import raiseload

from app.api.deps import CurrentUser, Db, Paging, get_owned_or_404, get_throttle
from app.api.naming import account_name
from app.models import (
    AccountChat,
    AccountFolder,
    AiTemplate,
    Campaign,
    CampaignAccount,
    CampaignPost,
    CampaignRecipient,
    CampaignTarget,
    Chat,
    Post,
    Publication,
    TgAccount,
)
from app.models.enums import (
    CampaignAiMode,
    CampaignStatus,
    ChatType,
    PostReview,
    PublicationStatus,
    RecipientStatus,
    TargetMode,
)
from app.schemas.campaigns import (
    AiPostOut,
    AiStateOut,
    CampaignAccountOut,
    CampaignCreate,
    CampaignDetailOut,
    CampaignOut,
    CampaignPostOut,
    CampaignTargetOut,
    CampaignUpdate,
    ChatOptionOut,
    ControlOut,
    GenerateOut,
    LastRunOut,
    PublicationStats,
    RecipientCountsOut,
    RecipientOut,
    RecipientRejected,
    RecipientsAddOut,
    RecipientsClearedOut,
    RecipientsIn,
    ReviewIn,
    ReviewOut,
    ScheduleCheckIn,
    ScheduleCheckOut,
    SkippedOut,
)
from app.schemas.common import Page
from app.schemas.posts import entities_out
from app.services.auth import Throttle
from app.services.posting import ai_campaign
from app.services.posting import campaigns as service
from app.services.posting import direct as direct_service
from app.services.posting.formatting import to_html, utf16_len

router = APIRouter(prefix="/campaigns", tags=["campaigns"])

AI_REQUESTS_PER_HOUR = 60
CHAT_IDS_MAX = 5000  # "add everything that matches" in the target picker
_PENDING = (PublicationStatus.PENDING, PublicationStatus.RETRY)


# ---- output ----


def _last_run(campaign: Campaign, titles: dict[int, str]) -> LastRunOut | None:
    data = campaign.last_run_result
    if not data:
        return None
    return LastRunOut(
        at=datetime.fromisoformat(data["at"]),
        created=data.get("created", 0),
        skipped=[
            SkippedOut(chat_id=s["chat_id"], chat_title=titles.get(s["chat_id"]), reason=s["reason"])
            for s in data.get("skipped", [])
        ],
        skipped_total=data.get("skipped_total", len(data.get("skipped", []))),
    )


async def _titles(db: Db, campaigns: list[Campaign]) -> dict[int, str]:
    ids = {s["chat_id"] for c in campaigns for s in (c.last_run_result or {}).get("skipped", []) if s["chat_id"]}
    if not ids:
        return {}
    return dict((await db.execute(select(Chat.id, Chat.title).where(Chat.id.in_(ids)))).all())


async def _stats(db: Db, ids: list[int]) -> dict[int, PublicationStats]:
    counts: dict[int, dict[PublicationStatus, int]] = {i: {} for i in ids}
    if ids:
        rows = await db.execute(
            select(Publication.campaign_id, Publication.status, func.count())
            .where(Publication.campaign_id.in_(ids))
            .group_by(Publication.campaign_id, Publication.status)
        )
        for campaign_id, status, n in rows:
            counts[campaign_id][status] = n
    return {
        i: PublicationStats(
            sent=c.get(PublicationStatus.SENT, 0),
            failed=c.get(PublicationStatus.FAILED, 0),
            pending=sum(c.get(s, 0) for s in _PENDING),
            skipped=c.get(PublicationStatus.SKIPPED, 0),
        )
        for i, c in counts.items()
    }


async def _review_counts(db: Db, ids: list[int]) -> dict[int, tuple[int, int]]:
    """campaign id -> (ready, pending) AI posts that were not used yet."""
    out: dict[int, tuple[int, int]] = {i: (0, 0) for i in ids}
    if ids:
        rows = await db.execute(
            select(Post.campaign_id, Post.review_status, func.count())
            .where(Post.campaign_id.in_(ids), Post.used_at.is_(None), Post.is_blocked.is_(False))
            .group_by(Post.campaign_id, Post.review_status)
        )
        for campaign_id, status, n in rows:
            ready, pending = out[campaign_id]
            if status == PostReview.APPROVED:
                ready = n
            elif status == PostReview.PENDING:
                pending = n
            out[campaign_id] = (ready, pending)
    return out


def _summary(
    c: Campaign, counts: tuple[int, int, int], stats: PublicationStats, pending: int, last: LastRunOut | None
) -> CampaignOut:
    posts, accounts, targets = counts
    return CampaignOut(
        id=c.id,
        name=c.name,
        status=c.status,
        target_mode=c.target_mode,
        sender_mode=c.sender_mode,
        schedule_type=c.schedule_type,
        next_run_at=c.next_run_at,
        last_run_at=c.last_run_at,
        starts_at=c.starts_at,
        ends_at=c.ends_at,
        ai_mode=c.ai_mode,
        direct_enabled=c.direct_enabled,
        recipients_total=c.recipients_total,
        posts_count=posts,
        accounts_count=accounts,
        targets_count=targets,
        pending_review=pending,
        stats=stats,
        last_run=last,
        created_at=c.created_at,
        updated_at=c.updated_at,
    )


async def _detail(db: Db, campaign_id: int) -> CampaignDetailOut:
    """The campaign read afresh (collections included), with names for the panel."""
    campaign = (
        await db.execute(select(Campaign).where(Campaign.id == campaign_id).execution_options(populate_existing=True))
    ).scalar_one()
    c = campaign
    post_ids = [cp.post_id for cp in c.posts]
    posts = {p.id: p for p in await db.scalars(select(Post).where(Post.id.in_(post_ids)))} if post_ids else {}
    acc_ids = [ca.account_id for ca in c.accounts]
    accounts = (
        {a.id: a for a in await db.scalars(select(TgAccount).where(TgAccount.id.in_(acc_ids)))} if acc_ids else {}
    )
    chat_ids = [t.chat_id for t in c.targets]
    chats = {x.id: x for x in await db.scalars(select(Chat).where(Chat.id.in_(chat_ids)))} if chat_ids else {}
    stats = (await _stats(db, [c.id]))[c.id]
    ready, pending = (await _review_counts(db, [c.id]))[c.id]
    last = _last_run(c, await _titles(db, [c]))
    template = await db.get(AiTemplate, c.ai_template_id) if c.ai_template_id else None

    base = _summary(c, (len(c.posts), len(c.accounts), len(c.targets)), stats, pending, last)
    return CampaignDetailOut(
        **base.model_dump(),
        allow_fallback=c.allow_fallback,
        post_rotation=c.post_rotation,
        run_at=c.run_at,
        interval_seconds=c.interval_seconds,
        cron=c.cron,
        timezone=c.timezone,
        comment_post_offset=c.comment_post_offset,
        comment_post_offset_to=c.comment_post_offset_to,
        skip_already_commented=c.skip_already_commented,
        pin=c.pin,
        silent=c.silent,
        delete_previous=c.delete_previous,
        pause_min_seconds=c.pause_min_seconds,
        pause_max_seconds=c.pause_max_seconds,
        idle_activity=c.idle_activity,
        activity_scope=c.activity_scope,
        activity_reaction_chance=c.activity_reaction_chance,
        activity_chat_ids=c.activity_chat_ids,
        ai_template_id=c.ai_template_id,
        auto_reply_template_id=c.auto_reply_template_id,
        ai_buffer=c.ai_buffer,
        posts=[
            CampaignPostOut(
                post_id=cp.post_id,
                title=posts[cp.post_id].title,
                text_preview=posts[cp.post_id].text[:120],
                media_count=len(posts[cp.post_id].media or []),
            )
            for cp in c.posts
            if cp.post_id in posts
        ],
        accounts=[
            CampaignAccountOut(account_id=a.id, name=account_name(a), status=a.status, is_premium=a.is_premium)
            for ca in c.accounts
            if (a := accounts.get(ca.account_id))
        ],
        targets=[
            CampaignTargetOut(
                chat_id=t.chat_id,
                title=x.title,
                username=x.username,
                type=x.type,
                has_comments=x.type == ChatType.CHANNEL and bool(x.linked_chat_id),
                enabled=t.enabled,
                account_id=t.account_id,
                comment_post_offset=t.comment_post_offset,
                comment_post_offset_to=t.comment_post_offset_to,
            )
            for t in c.targets
            if (x := chats.get(t.chat_id))
        ],
        problems=service.readiness_problems(c),
        ai=AiStateOut(template_name=template.name if template else None, ready=ready, pending=pending)
        if c.ai_mode != CampaignAiMode.OFF or c.ai_template_id
        else None,
    )


async def _owned(db: Db, campaign_id: int, user_id: int) -> Campaign:
    return await get_owned_or_404(db, Campaign, campaign_id, user_id)


def _changes(body: CampaignUpdate | CampaignCreate) -> dict[str, Any]:
    values = {k: getattr(body, k) for k in body.model_fields_set}
    if values.get("targets") is not None:
        values["targets"] = [t.model_dump() for t in body.targets or []]
    return values


# ---- list, create ----


@router.get("")
async def list_campaigns(
    user: CurrentUser,
    db: Db,
    paging: Paging,
    status: Annotated[CampaignStatus | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=100, description="Search in the name")] = None,
) -> Page[CampaignOut]:
    """Campaigns, newest first, with counters, the last run's skipped targets and AI posts waiting for approval."""
    where = [Campaign.user_id == user.id]
    if status is not None:
        where.append(Campaign.status == status)
    if q and q.strip():
        where.append(func.lower(Campaign.name).contains(q.strip().lower(), autoescape=True))
    total = await db.scalar(select(func.count()).select_from(Campaign).where(*where)) or 0
    campaigns = list(
        (
            await db.scalars(
                select(Campaign)
                .where(*where)
                .options(raiseload(Campaign.posts), raiseload(Campaign.accounts), raiseload(Campaign.targets))
                .order_by(Campaign.id.desc())
                .limit(paging.limit)
                .offset(paging.offset)
            )
        ).all()
    )
    ids = [c.id for c in campaigns]

    async def count(model: Any) -> dict[int, int]:
        if not ids:
            return {}
        rows = await db.execute(
            select(model.campaign_id, func.count()).where(model.campaign_id.in_(ids)).group_by(model.campaign_id)
        )
        return dict(rows.all())

    posts, accounts, targets = await count(CampaignPost), await count(CampaignAccount), await count(CampaignTarget)
    stats, reviews, titles = await _stats(db, ids), await _review_counts(db, ids), await _titles(db, campaigns)
    items = [
        _summary(
            c,
            (posts.get(c.id, 0), accounts.get(c.id, 0), targets.get(c.id, 0)),
            stats[c.id],
            reviews[c.id][1],
            _last_run(c, titles),
        )
        for c in campaigns
    ]
    return Page[CampaignOut](items=items, total=total, limit=paging.limit, offset=paging.offset)


@router.post("", status_code=201)
async def create_campaign(body: CampaignCreate, user: CurrentUser, db: Db) -> CampaignDetailOut:
    """A new campaign in DRAFT. Problems with the data are reported by code (`CampaignError`); start it separately."""
    values = _changes(body)
    campaign = await service.create_campaign(db, user.id, values.pop("name"), **values)
    await db.commit()
    return await _detail(db, campaign.id)


# ---- chats to choose targets from (static paths before {campaign_id}) ----


def _chat_option_query(
    user_id: int, account_ids: list[int], mode: TargetMode, q: str | None, folder_chat_ids: list[int] | None
):
    writable = case(
        (
            (AccountChat.is_excluded.is_(False))
            & ((Chat.type == ChatType.CHANNEL) | (AccountChat.rights["send_text"].as_boolean().is_(True))),
            1,
        ),
        else_=0,
    )
    stmt = (
        select(
            Chat,
            func.count(AccountChat.id).label("accounts"),
            func.coalesce(func.sum(writable), 0).label("usable"),
        )
        .join(AccountChat, AccountChat.chat_id == Chat.id)
        .join(TgAccount, TgAccount.id == AccountChat.account_id)
        .where(TgAccount.user_id == user_id, AccountChat.account_id.in_(account_ids), AccountChat.is_member.is_(True))
        .group_by(Chat.id)
    )
    if mode == TargetMode.DIRECT:
        stmt = stmt.where(false())  # a private-messages campaign has no chats to choose
    elif mode == TargetMode.CHANNELS:
        stmt = stmt.where(Chat.type == ChatType.CHANNEL, Chat.linked_chat_id.is_not(None))
    elif mode == TargetMode.GROUPS:
        stmt = stmt.where(Chat.type != ChatType.CHANNEL)
    else:
        stmt = stmt.where(or_(Chat.type != ChatType.CHANNEL, Chat.linked_chat_id.is_not(None)))
    if q and q.strip():
        needle = q.strip().lower()
        stmt = stmt.where(
            or_(
                func.lower(Chat.title).contains(needle, autoescape=True),
                func.lower(func.coalesce(Chat.username, "")).contains(needle, autoescape=True),
            )
        )
    if folder_chat_ids is not None:
        stmt = stmt.where(Chat.id.in_(folder_chat_ids))
    return stmt.having(func.coalesce(func.sum(writable), 0) > 0)


async def _folder_chats(db: Db, user_id: int, folder_id: int | None) -> list[int] | None:
    if folder_id is None:
        return None
    folder = await db.scalar(
        select(AccountFolder)
        .join(TgAccount, TgAccount.id == AccountFolder.account_id)
        .where(AccountFolder.id == folder_id, TgAccount.user_id == user_id)
    )
    return list(folder.chat_ids or []) if folder else []  # an unknown folder matches nothing


def _chat_option(chat: Chat, accounts: int, usable: Any) -> ChatOptionOut:
    return ChatOptionOut(
        chat_id=chat.id,
        title=chat.title,
        username=chat.username,
        type=chat.type,
        members_count=chat.members_count,
        has_comments=chat.type == ChatType.CHANNEL and bool(chat.linked_chat_id),
        accounts=accounts,
        usable_accounts=int(usable),
    )


@router.get("/chat-options")
async def chat_options(
    user: CurrentUser,
    db: Db,
    paging: Paging,
    account_id: Annotated[list[int], Query(min_length=1, description="The campaign's accounts")],
    mode: Annotated[
        TargetMode, Query(description="groups = groups only, channels = channels with comments")
    ] = TargetMode.GROUPS,
    folder_id: Annotated[int | None, Query(description="Only chats of this folder")] = None,
    q: Annotated[str | None, Query(max_length=64)] = None,
) -> Page[ChatOptionOut]:
    """Chats the campaign can send to: the ones its accounts are members of and may write in (channels without
    comments and chats where nobody can write are left out). One row per chat, however many accounts are in it."""
    stmt = _chat_option_query(user.id, account_id, mode, q, await _folder_chats(db, user.id, folder_id))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (
        await db.execute(stmt.order_by(func.lower(Chat.title), Chat.id).limit(paging.limit).offset(paging.offset))
    ).all()
    items = [_chat_option(*row) for row in rows]
    return Page[ChatOptionOut](items=items, total=total, limit=paging.limit, offset=paging.offset)


@router.get("/chat-options/all")
async def all_chat_options(
    user: CurrentUser,
    db: Db,
    account_id: Annotated[list[int], Query(min_length=1)],
    mode: Annotated[TargetMode, Query()] = TargetMode.GROUPS,
    folder_id: Annotated[int | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=64)] = None,
) -> list[ChatOptionOut]:
    """Everything `chat-options` matches in one answer (up to 5000): for "add all of these" without paging."""
    stmt = _chat_option_query(user.id, account_id, mode, q, await _folder_chats(db, user.id, folder_id))
    rows = (await db.execute(stmt.order_by(func.lower(Chat.title), Chat.id).limit(CHAT_IDS_MAX))).all()
    return [_chat_option(*row) for row in rows]


# ---- one campaign ----


@router.post("/schedule-check")
async def check_schedule(body: ScheduleCheckIn, user: CurrentUser, db: Db) -> ScheduleCheckOut:
    """How long one round over all chats takes for the busiest account (its pause and hourly / daily limits). The form
    shows it while it is being filled in; nothing is saved and nothing is refused (ADR-040)."""
    draft = Campaign(
        user_id=user.id,
        schedule_type=body.schedule_type,
        interval_seconds=body.interval_seconds,
        cron=body.cron,
        timezone=body.timezone,
        target_mode=body.target_mode,
        sender_mode=body.sender_mode,
        allow_fallback=body.allow_fallback,
        pause_min_seconds=body.pause_min_seconds,
        pause_max_seconds=body.pause_max_seconds,
        idle_activity=body.idle_activity,
    )
    draft.accounts = [CampaignAccount(account_id=i) for i in dict.fromkeys(body.account_ids)]
    draft.targets = [
        CampaignTarget(chat_id=t.chat_id, enabled=t.enabled, account_id=t.account_id) for t in body.targets
    ]
    report = await service.evaluate_schedule_load(db, draft)
    account = await db.get(TgAccount, report.account_id) if report.account_id else None
    return ScheduleCheckOut(
        repeating=report.gap_seconds is not None,
        required_seconds=report.required_seconds,
        current_seconds=report.gap_seconds,
        sends_per_account=report.sends_per_account,
        pause_seconds=report.pause_seconds,
        wanted_seconds=report.wanted_seconds,
        limit_per_hour=report.limit_per_hour,
        limit_per_day=report.limit_per_day,
        account_id=report.account_id,
        account_name=account_name(account) if account and account.user_id == user.id else None,
    )


@router.get("/{campaign_id}")
async def get_campaign(campaign_id: int, user: CurrentUser, db: Db) -> CampaignDetailOut:
    await _owned(db, campaign_id, user.id)
    return await _detail(db, campaign_id)


@router.patch("/{campaign_id}")
async def update_campaign(campaign_id: int, body: CampaignUpdate, user: CurrentUser, db: Db) -> CampaignDetailOut:
    """Changes the fields that are sent; lists (posts, accounts, targets) are replaced as a whole. A running campaign
    re-counts its next run when the schedule changed."""
    campaign = await _owned(db, campaign_id, user.id)
    await service.update_campaign(db, campaign, **_changes(body))
    await db.commit()
    return await _detail(db, campaign_id)


@router.delete("/{campaign_id}", status_code=204)
async def delete_campaign(campaign_id: int, user: CurrentUser, db: Db) -> None:
    """A running campaign must be stopped first (409 `CAMPAIGN_ACTIVE`). Its publications stay in the history."""
    campaign = await _owned(db, campaign_id, user.id)
    await service.delete_campaign(db, campaign, user.id)
    await db.commit()


@router.post("/{campaign_id}/start")
async def start_campaign(campaign_id: int, user: CurrentUser, db: Db) -> ControlOut:
    """Draft / paused / finished -> running. 422 `CAMPAIGN_NOT_READY` lists what is missing in `params.problems`."""
    campaign = await _owned(db, campaign_id, user.id)
    await service.start_campaign(db, campaign)
    await db.commit()
    return ControlOut(campaign=await _detail(db, campaign_id), skipped_sends=0)


@router.post("/{campaign_id}/pause")
async def pause_campaign(campaign_id: int, user: CurrentUser, db: Db) -> ControlOut:
    campaign = await _owned(db, campaign_id, user.id)
    skipped = await service.pause_campaign(db, campaign)
    await db.commit()
    return ControlOut(campaign=await _detail(db, campaign_id), skipped_sends=skipped)


@router.post("/{campaign_id}/stop")
async def stop_campaign(campaign_id: int, user: CurrentUser, db: Db) -> ControlOut:
    campaign = await _owned(db, campaign_id, user.id)
    skipped = await service.stop_campaign(db, campaign)
    await db.commit()
    return ControlOut(campaign=await _detail(db, campaign_id), skipped_sends=skipped)


# ---- AI posts waiting for approval ----


def _ai_post(post: Post) -> AiPostOut:
    return AiPostOut(
        id=post.id,
        title=post.title,
        html=to_html(post.text, post.entities),
        text=post.text,
        entities=entities_out(post.entities),
        length=utf16_len(post.text),
        has_premium_content=post.has_premium_content,
        review_status=post.review_status,
        source=post.source,
        used_at=post.used_at,
        created_at=post.created_at,
    )


@router.get("/{campaign_id}/ai-posts")
async def list_ai_posts(
    campaign_id: int,
    user: CurrentUser,
    db: Db,
    paging: Paging,
    review: Annotated[PostReview, Query(description="pending = waiting for approval")] = PostReview.PENDING,
) -> Page[AiPostOut]:
    """Posts the AI wrote for this campaign, oldest first. Edit one with `PATCH /posts/{id}`."""
    campaign = await _owned(db, campaign_id, user.id)
    where = [Post.campaign_id == campaign.id, Post.review_status == review]
    total = await db.scalar(select(func.count()).select_from(Post).where(*where)) or 0
    rows = await db.scalars(select(Post).where(*where).order_by(Post.id).limit(paging.limit).offset(paging.offset))
    return Page[AiPostOut](items=[_ai_post(p) for p in rows], total=total, limit=paging.limit, offset=paging.offset)


@router.post("/{campaign_id}/ai-posts/review")
async def review_ai_posts(campaign_id: int, body: ReviewIn, user: CurrentUser, db: Db) -> ReviewOut:
    """Approves (later runs use them) or rejects posts that wait for approval. Other campaigns' posts are ignored."""
    campaign = await _owned(db, campaign_id, user.id)
    own = list(await db.scalars(select(Post.id).where(Post.id.in_(body.post_ids), Post.campaign_id == campaign.id)))
    changed = await ai_campaign.review_posts(db, user.id, own, approve=body.action == "approve")
    await db.commit()
    return ReviewOut(changed=changed)


@router.post("/{campaign_id}/ai-posts/generate", status_code=201)
async def generate_ai_posts(
    campaign_id: int, user: CurrentUser, db: Db, throttle: Annotated[Throttle, Depends(get_throttle)]
) -> GenerateOut:
    """Fills the buffer of AI posts now (they are otherwise made by the worker while the campaign runs), so they can be
    approved before the start. Takes a few seconds; `created: 0` = the buffer is already full."""
    campaign = await _owned(db, campaign_id, user.id)
    key = f"throttle:ai:{user.id}"
    await throttle.check(key, AI_REQUESTS_PER_HOUR)
    await throttle.hit(key, 3600)
    created = await ai_campaign.generate_campaign_posts(db, campaign)
    state = await ai_campaign.posts_state(db, campaign.id)
    return GenerateOut(created=created, ready=state.ready, pending=state.pending)


# ---- private messages: the list of people (ADR-044) ----


@router.post("/{campaign_id}/recipients", status_code=201)
async def add_recipients(campaign_id: int, body: RecipientsIn, user: CurrentUser, db: Db) -> RecipientsAddOut:
    """Add the people of the pasted text (@username, t.me/username, +phone) to the campaign's list. Duplicates and
    lines that cannot be used are reported, the rest is added; a bare number is refused (a Telegram id alone is not
    enough to write to someone). At most 5000 people per campaign."""
    campaign = await _owned(db, campaign_id, user.id)
    report = await direct_service.add_recipients(db, campaign, body.text)
    await db.commit()
    return RecipientsAddOut(
        added=report.added,
        duplicates=report.duplicates,
        rejected=[RecipientRejected(raw=raw, code=code) for raw, code in report.rejected[:200]],
        total=report.total,
    )


@router.get("/{campaign_id}/recipients")
async def list_recipients(
    campaign_id: int,
    user: CurrentUser,
    db: Db,
    paging: Paging,
    status: Annotated[RecipientStatus | None, Query()] = None,
) -> Page[RecipientOut]:
    await _owned(db, campaign_id, user.id)
    where = [CampaignRecipient.campaign_id == campaign_id]
    if status is not None:
        where.append(CampaignRecipient.status == status)
    total = await db.scalar(select(func.count()).select_from(CampaignRecipient).where(*where)) or 0
    rows = list(
        await db.scalars(
            select(CampaignRecipient)
            .where(*where)
            .order_by(CampaignRecipient.id)
            .limit(paging.limit)
            .offset(paging.offset)
        )
    )
    accounts = {
        a.id: a
        for a in await db.scalars(
            select(TgAccount).where(TgAccount.id.in_({r.account_id for r in rows if r.account_id}))
        )
    }
    items = [
        RecipientOut.model_validate(r).model_copy(
            update={"account_name": account_name(accounts[r.account_id]) if r.account_id in accounts else None}
        )
        for r in rows
    ]
    return Page[RecipientOut](items=items, total=total, limit=paging.limit, offset=paging.offset)


@router.get("/{campaign_id}/recipients/counts")
async def recipient_counts(campaign_id: int, user: CurrentUser, db: Db) -> RecipientCountsOut:
    await _owned(db, campaign_id, user.id)
    return RecipientCountsOut(**await direct_service.counts(db, campaign_id))


@router.delete("/{campaign_id}/recipients")
async def clear_recipients(campaign_id: int, user: CurrentUser, db: Db) -> RecipientsClearedOut:
    """Remove the people nothing was sent to yet (what was sent stays as the record)."""
    campaign = await _owned(db, campaign_id, user.id)
    removed = await direct_service.clear_pending(db, campaign)
    await db.commit()
    return RecipientsClearedOut(removed=removed, total=campaign.recipients_total)
