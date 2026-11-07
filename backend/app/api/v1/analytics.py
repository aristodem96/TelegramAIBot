from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.api.deps import CurrentUser, Db, Paging, get_owned_or_404
from app.api.errors import NotFound
from app.models import Campaign, TgAccount
from app.models.enums import AccountStatus, CampaignStatus, ChatType, PublicationStatus
from app.schemas.analytics import (
    AccountStatsDetailOut,
    AccountStatsOut,
    CampaignStatsDetailOut,
    CampaignStatsOut,
    ChatStatsDetailOut,
    ChatStatsOut,
    ErrorSummaryOut,
    OverviewOut,
)
from app.schemas.common import Page
from app.services.analytics import stats
from app.services.analytics.period import resolve_period
from app.services.analytics.stats import Scope

router = APIRouter(prefix="/analytics", tags=["analytics"])

_FROM = Query(description="Start of the period (inclusive). Without a zone: the user's time zone. Default: 7 days ago")
_TO = Query(description="End of the period (exclusive). Default: the end of today in the user's time zone")


async def get_scope(
    user: CurrentUser,
    date_from: Annotated[datetime | None, _FROM] = None,
    date_to: Annotated[datetime | None, _TO] = None,
    account_id: Annotated[list[int] | None, Query(description="Only these accounts")] = None,
    premium: Annotated[bool | None, Query(description="Only Premium (true) or only regular (false) accounts")] = None,
    campaign_id: Annotated[list[int] | None, Query(description="Only these campaigns")] = None,
) -> Scope:
    """The user, the period and the filters shared by every statistics request."""
    period = resolve_period(date_from, date_to, user.timezone)
    return Scope(user.id, period, account_id or None, premium, campaign_id or None)


ScopeDep = Annotated[Scope, Depends(get_scope)]


async def get_period_scope(
    user: CurrentUser,
    date_from: Annotated[datetime | None, _FROM] = None,
    date_to: Annotated[datetime | None, _TO] = None,
) -> Scope:
    """For the detail pages of one object: only the period (the object itself is the filter)."""
    return Scope(user.id, resolve_period(date_from, date_to, user.timezone))


PeriodDep = Annotated[Scope, Depends(get_period_scope)]


@router.get("/overview")
async def get_overview(scope: ScopeDep, db: Db) -> OverviewOut:
    """Dashboard: sends by outcome, success rate, the chart over time, accounts by state / Premium, campaigns."""
    return await stats.overview(db, scope)


@router.get("/accounts")
async def list_account_stats(
    scope: ScopeDep,
    db: Db,
    paging: Paging,
    status: Annotated[list[AccountStatus] | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=64, description="Search in name, @username and phone")] = None,
    sort: Annotated[Literal["problems", "name", "sent", "success_rate"], Query()] = "problems",
) -> Page[AccountStatsOut]:
    """Accounts with their numbers for the period, FloodWait, chats by pool state and the last error."""
    accounts = await stats.own_accounts(db, scope)
    if status:
        accounts = [a for a in accounts if a.status in status]
    if q and q.strip():
        needle = q.strip().lower()
        accounts = [
            a for a in accounts if needle in " ".join(filter(None, [a.first_name, a.username, a.phone])).lower()
        ]
    rows = stats.sort_accounts(await stats.account_rows(db, scope, accounts), sort)
    page = rows[paging.offset : paging.offset + paging.limit]
    return Page[AccountStatsOut](items=page, total=len(rows), limit=paging.limit, offset=paging.offset)


@router.get("/accounts/{account_id}")
async def get_account_stats(account_id: int, scope: PeriodDep, db: Db, user: CurrentUser) -> AccountStatsDetailOut:
    """One account: numbers, chart, Premium history, FloodWait events, error groups and how it works in each chat."""
    account = await get_owned_or_404(db, TgAccount, account_id, user.id)
    return await stats.account_detail(db, scope, account)


@router.get("/chats")
async def list_chat_stats(
    scope: ScopeDep,
    db: Db,
    paging: Paging,
    type: Annotated[list[ChatType] | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=64, description="Search in title and @username")] = None,
    sort: Annotated[Literal["failed", "sent", "title"], Query()] = "failed",
) -> Page[ChatStatsOut]:
    """Chats the user's accounts belong to: who posts there, numbers for the period, restrictions, last success."""
    items, total = await stats.chat_page(
        db, scope, q=q, types=type, sort=sort, limit=paging.limit, offset=paging.offset
    )
    return Page[ChatStatsOut](items=items, total=total, limit=paging.limit, offset=paging.offset)


@router.get("/chats/{chat_id}")
async def get_chat_stats(chat_id: int, scope: PeriodDep, db: Db) -> ChatStatsDetailOut:
    """One chat: its accounts (who can write, who posts), chart, error groups. 404 when none of the user's accounts
    is in it."""
    detail = await stats.chat_detail(db, scope, chat_id)
    if detail is None:
        raise NotFound()
    return detail


@router.get("/campaigns")
async def list_campaign_stats(
    scope: ScopeDep,
    db: Db,
    paging: Paging,
    status: Annotated[list[CampaignStatus] | None, Query()] = None,
) -> Page[CampaignStatsOut]:
    """Campaigns with their numbers for the period and the next run."""
    where = [Campaign.user_id == scope.user_id]
    if scope.campaign_ids:
        where.append(Campaign.id.in_(scope.campaign_ids))
    if status:
        where.append(Campaign.status.in_(status))
    campaigns = list(await db.scalars(select(Campaign).where(*where).order_by(Campaign.id.desc())))
    rows = await stats.campaign_rows(db, scope, campaigns)
    page = rows[paging.offset : paging.offset + paging.limit]
    return Page[CampaignStatsOut](items=page, total=len(rows), limit=paging.limit, offset=paging.offset)


@router.get("/campaigns/{campaign_id}")
async def get_campaign_stats(campaign_id: int, scope: PeriodDep, db: Db, user: CurrentUser) -> CampaignStatsDetailOut:
    """One campaign: progress (all time), the period's numbers, the split by chat and account, next runs."""
    campaign = await get_owned_or_404(db, Campaign, campaign_id, user.id)
    return await stats.campaign_detail(db, scope, campaign)


@router.get("/errors")
async def get_error_summary(
    scope: ScopeDep,
    db: Db,
    chat_id: Annotated[int | None, Query(description="Only errors in this chat")] = None,
    code: Annotated[str | None, Query(max_length=64, description="Only this error code")] = None,
    status: Annotated[
        list[PublicationStatus] | None,
        Query(description="Which outcomes count as errors. Default: failed and retry (will be tried again)"),
    ] = None,
) -> ErrorSummaryOut:
    """Why sends fail: error codes grouped, with how many accounts and chats they touch. The journal itself is
    `GET /publications` with the same filters and `status=failed`."""
    scoped = Scope(scope.user_id, scope.period, scope.account_ids, scope.premium, scope.campaign_ids, chat_id)
    statuses = tuple(status) if status else stats.ERROR_STATUSES
    return await stats.error_summary(db, scoped, statuses, code)
