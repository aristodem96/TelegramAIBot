from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select

from app.api.deps import CurrentUser, Db, Paging, client_ip, get_owned_or_404
from app.api.errors import NotFound
from app.models import Campaign, TgAccount
from app.models.enums import AccountStatus, CampaignStatus, ChatType, PublicationStatus
from app.schemas.analytics import (
    AccountActivityOut,
    AccountStatsDetailOut,
    AccountStatsOut,
    CampaignStatsDetailOut,
    CampaignStatsOut,
    ChatStatsDetailOut,
    ChatStatsOut,
    ErrorSummaryOut,
    LimitsOut,
    OverviewOut,
)
from app.schemas.common import Page
from app.services.analytics import export, limits, stats
from app.services.analytics.period import Period, resolve_period
from app.services.analytics.stats import Scope
from app.services.billing.limits import ANALYTICS_BASIC_DAYS, require_analytics
from app.services.events import audit

router = APIRouter(prefix="/analytics", tags=["analytics"])

_FROM = Query(description="Start of the period (inclusive). Without a zone: the user's time zone. Default: 7 days ago")
_TO = Query(description="End of the period (exclusive). Default: the end of today in the user's time zone")


async def check_period(db: Db, user_id: int, period: Period) -> None:
    """The basic analytics level looks at most `ANALYTICS_BASIC_DAYS` days at a time (ADR-028)."""
    if period.end - period.start > timedelta(days=ANALYTICS_BASIC_DAYS):
        await require_analytics(db, user_id, "full", "period", max_days=ANALYTICS_BASIC_DAYS)


async def get_scope(
    user: CurrentUser,
    db: Db,
    date_from: Annotated[datetime | None, _FROM] = None,
    date_to: Annotated[datetime | None, _TO] = None,
    account_id: Annotated[list[int] | None, Query(description="Only these accounts")] = None,
    premium: Annotated[bool | None, Query(description="Only Premium (true) or only regular (false) accounts")] = None,
    campaign_id: Annotated[list[int] | None, Query(description="Only these campaigns")] = None,
) -> Scope:
    """The user, the period and the filters shared by every statistics request."""
    period = resolve_period(date_from, date_to, user.timezone)
    await check_period(db, user.id, period)
    return Scope(user.id, period, account_id or None, premium, campaign_id or None)


ScopeDep = Annotated[Scope, Depends(get_scope)]


async def get_period_scope(
    user: CurrentUser,
    db: Db,
    date_from: Annotated[datetime | None, _FROM] = None,
    date_to: Annotated[datetime | None, _TO] = None,
) -> Scope:
    """For the detail pages of one object: only the period (the object itself is the filter)."""
    period = resolve_period(date_from, date_to, user.timezone)
    await check_period(db, user.id, period)
    return Scope(user.id, period)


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
    await require_analytics(db, user.id, "full", "details")
    account = await get_owned_or_404(db, TgAccount, account_id, user.id)
    return await stats.account_detail(db, scope, account)


@router.get("/accounts/{account_id}/activity")
async def get_account_activity(account_id: int, scope: PeriodDep, db: Db, user: CurrentUser) -> AccountActivityOut:
    """What the account did per hour / day (posts, comments, private messages, joins, leaves, dialogs) and the
    incidents (FloodWait, PeerFlood, SpamBot, a dead session) with what was done before each (ADR-050)."""
    await require_analytics(db, user.id, "full", "details")
    account = await get_owned_or_404(db, TgAccount, account_id, user.id)
    timelines, incidents = await limits.load_timelines(db, [account], scope.period)
    return limits.account_activity(account, timelines[account.id], incidents[account.id], scope.period)


@router.get("/limits")
async def get_activity_limits(scope: ScopeDep, db: Db, user: CurrentUser) -> LimitsOut:
    """Across the accounts: the typical amounts before an incident of each kind and a day with trouble vs without."""
    await require_analytics(db, user.id, "full", "details")
    accounts = await stats.own_accounts(db, scope)
    timelines, incidents = await limits.load_timelines(db, accounts, scope.period)
    out = limits.build_limits(accounts, timelines, incidents, scope.period)
    end = min(scope.period.end, datetime.now(UTC))  # hours whose next 24 hours have not come yet say nothing
    out.lines = limits.risk_lines(accounts, timelines, incidents, scope.period.start, end)
    return out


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
async def get_chat_stats(chat_id: int, scope: PeriodDep, db: Db, user: CurrentUser) -> ChatStatsDetailOut:
    """One chat: its accounts (who can write, who posts), chart, error groups. 404 when none of the user's accounts
    is in it."""
    await require_analytics(db, user.id, "full", "details")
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
    await require_analytics(db, user.id, "full", "details")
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


ExportKind = Literal["publications", "errors", "accounts", "chats", "campaigns"]


@router.get("/export/{kind}", response_class=Response, responses={200: {"content": {"text/csv": {}}}})
async def export_csv(
    kind: ExportKind,
    scope: ScopeDep,
    db: Db,
    user: CurrentUser,
    request: Request,
    status: Annotated[list[PublicationStatus] | None, Query(description="publications only: these outcomes")] = None,
) -> Response:
    """The statistics of the period (and the filters of the dashboard) as a CSV file for a spreadsheet: `publications`
    (every send), `errors` (grouped), `accounts`, `chats`, `campaigns`. Plan level `full_export` (ADR-028). The file is
    UTF-8 with BOM; sends are cut at 50 000 rows (`X-Export-Truncated: true`). Every export goes to the audit log."""
    await require_analytics(db, user.id, "full_export", "export")
    truncated = False
    if kind == "publications":
        (headers, rows), truncated = await export.publications_table(db, scope, status)
    elif kind == "errors":
        headers, rows = await export.errors_table(db, scope)
    elif kind == "accounts":
        headers, rows = await export.accounts_table(db, scope)
    elif kind == "chats":
        headers, rows = await export.chats_table(db, scope)
    else:
        headers, rows = await export.campaigns_table(db, scope)
    audit(db, user.id, "analytics.export", "user", user.id, ip=client_ip(request), kind=kind, rows=len(rows),
          truncated=truncated)  # fmt: skip
    await db.commit()
    tz = scope.period.tz
    first = scope.period.start.astimezone(tz).date()
    last = (scope.period.end - timedelta(seconds=1)).astimezone(tz).date()
    return Response(
        content=export.to_csv(headers, rows),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{kind}_{first}_{last}.csv"',
            "X-Export-Truncated": "true" if truncated else "false",
            "Cache-Control": "no-store",
        },
    )
