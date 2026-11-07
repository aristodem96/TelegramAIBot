"""Statistics for the panel (docs/modules/analytics.md): everything is counted from `Publication` (the outcome of
every send) and `AccountEvent` (FloodWait, Premium changes) inside one user's data.

Time of a send is its planned / retry time (`scheduled_at`), the same as in the history, so a number here and the
history list filtered the same way always agree.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select, distinct, func, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.naming import account_name
from app.core.config import get_settings
from app.models import AccountChat, AccountEvent, Campaign, Chat, Publication, TgAccount
from app.models.enums import (
    AccountEventType,
    AccountStatus,
    CampaignStatus,
    ChatType,
    PublicationStatus,
    ScheduleType,
)
from app.schemas.analytics import (
    AccountChatsBlock,
    AccountChatStatsOut,
    AccountsBlock,
    AccountStatsDetailOut,
    AccountStatsOut,
    CampaignAccountStats,
    CampaignChatStats,
    CampaignProgress,
    CampaignsBlock,
    CampaignStatsDetailOut,
    CampaignStatsOut,
    ChatAccountStatsOut,
    ChatStatsDetailOut,
    ChatStatsOut,
    ErrorGroup,
    ErrorRef,
    ErrorSummaryOut,
    FloodEvent,
    FloodStats,
    OverviewOut,
    PeriodOut,
    PremiumChange,
    SeriesPoint,
    Totals,
)
from app.services.analytics.period import Period, bucket_key, bucket_keys
from app.services.posting.schedule import ScheduleError, next_run
from app.services.telegram.errors import CATALOG
from app.services.telegram.rights import can_send_text

S = PublicationStatus
ERROR_STATUSES = (S.FAILED, S.RETRY)  # sends that hit an error (retry = it will be tried again)
QUEUED = (S.PENDING, S.RETRY)
CATEGORY_BY_CODE = {info.code: info.category.value for info in CATALOG.values()}
# Group-wide bans (Telegram flags) that matter for a post, in the order the panel lists them.
RESTRICTION_FLAGS = (
    "send_messages",
    "send_plain",
    "send_media",
    "send_photos",
    "send_videos",
    "send_docs",
    "send_audios",
    "send_stickers",
    "send_gifs",
    "embed_links",
    "send_polls",
)
CHAT_ROWS_LIMIT = 500  # chats listed in one account's detail
CAMPAIGN_ROWS_LIMIT = 200
FLOOD_EVENTS_LIMIT = 50
NEXT_RUNS = 5


@dataclass(frozen=True)
class Scope:
    """What the numbers are about. `user_id` is always set: nothing outside the user's data is ever counted."""

    user_id: int
    period: Period
    account_ids: list[int] | None = None
    premium: bool | None = None
    campaign_ids: list[int] | None = None
    chat_id: int | None = None

    def where(self) -> list:
        """Conditions on `Publication` joined with `TgAccount`."""
        conditions: list[Any] = [
            Publication.user_id == self.user_id,
            Publication.scheduled_at >= self.period.start,
            Publication.scheduled_at < self.period.end,
        ]
        if self.account_ids:
            conditions.append(Publication.account_id.in_(self.account_ids))
        if self.campaign_ids:
            conditions.append(Publication.campaign_id.in_(self.campaign_ids))
        if self.chat_id is not None:
            conditions.append(Publication.chat_id == self.chat_id)
        if self.premium is not None:
            conditions.append(TgAccount.is_premium.is_(self.premium))
        return conditions


def period_out(period: Period) -> PeriodOut:
    return PeriodOut(date_from=period.start, date_to=period.end, bucket=period.bucket, timezone=period.tz_name)


def success_rate(sent: int, failed: int) -> float | None:
    done = sent + failed
    return round(sent * 100 / done, 1) if done else None


def make_totals(sent: int = 0, failed: int = 0, skipped: int = 0, queued: int = 0) -> Totals:
    return Totals(sent=sent, failed=failed, skipped=skipped, queued=queued, success_rate=success_rate(sent, failed))


def _count_columns() -> list:
    return [
        func.count().filter(Publication.status == S.SENT).label("sent"),
        func.count().filter(Publication.status == S.FAILED).label("failed"),
        func.count().filter(Publication.status == S.SKIPPED).label("skipped"),
        func.count().filter(Publication.status.in_(QUEUED)).label("queued"),
    ]


def _totals_of(row: Any) -> Totals:
    return make_totals(row.sent, row.failed, row.skipped, row.queued)


def _publications(*columns: Any, scope: Scope) -> Select:
    """A select over the user's sends in the scope; `TgAccount` is joined for the Premium filter and names."""
    return (
        select(*columns)
        .select_from(Publication)
        .join(TgAccount, TgAccount.id == Publication.account_id)
        .where(*scope.where())
    )


async def totals(db: AsyncSession, scope: Scope) -> Totals:
    row = (await db.execute(_publications(*_count_columns(), scope=scope))).one()
    return _totals_of(row)


async def totals_by(db: AsyncSession, scope: Scope, column: Any) -> dict[Any, Totals]:
    """Totals per value of a `Publication` column (account_id, chat_id, campaign_id)."""
    rows = await db.execute(_publications(column, *_count_columns(), scope=scope).group_by(column))
    return {row[0]: _totals_of(row) for row in rows}


async def series(db: AsyncSession, scope: Scope) -> list[SeriesPoint]:
    period = scope.period
    local = func.date_trunc(period.bucket, func.timezone(period.tz_name, Publication.scheduled_at))
    rows = await db.execute(_publications(local.label("bucket"), *_count_columns()[:3], scope=scope).group_by(local))
    found = {bucket_key(row.bucket, period.bucket): row for row in rows}
    points = []
    for key in bucket_keys(period):
        row = found.get(key)
        points.append(SeriesPoint(t=key, sent=row.sent if row else 0, failed=row.failed if row else 0,
                                  skipped=row.skipped if row else 0))  # fmt: skip
    return points


async def error_groups(
    db: AsyncSession,
    scope: Scope,
    statuses: tuple[PublicationStatus, ...] = ERROR_STATUSES,
    code: str | None = None,
) -> list[ErrorGroup]:
    """Errors of the selection grouped by code, most frequent first."""
    where = [Publication.error_code.is_not(None), Publication.status.in_(statuses)]
    if code:
        where.append(Publication.error_code == code)
    rows = await db.execute(
        _publications(
            Publication.error_code,
            func.count().label("n"),
            func.count(distinct(Publication.account_id)).label("accounts"),
            func.count(distinct(Publication.chat_id)).label("chats"),
            func.max(Publication.scheduled_at).label("last_at"),
            scope=scope,
        )
        .where(*where)
        .group_by(Publication.error_code)
        .order_by(func.count().desc(), Publication.error_code)
    )
    return [
        ErrorGroup(
            code=row.error_code,
            category=CATEGORY_BY_CODE.get(row.error_code),
            count=row.n,
            accounts=row.accounts,
            chats=row.chats,
            last_at=row.last_at,
        )
        for row in rows
    ]


async def error_summary(
    db: AsyncSession, scope: Scope, statuses: tuple[PublicationStatus, ...] = ERROR_STATUSES, code: str | None = None
) -> ErrorSummaryOut:
    groups = await error_groups(db, scope, statuses, code)
    return ErrorSummaryOut(period=period_out(scope.period), total=sum(g.count for g in groups), groups=groups)


async def _last_errors(
    db: AsyncSession, user_id: int, key: str, ids: list[int], extra: list | None = None
) -> dict[int, ErrorRef]:
    """The latest failed / retried send per account (`key="account_id"`) or chat (`"chat_id"`) with the chat's title:
    any time, not only the period."""
    if not ids:
        return {}
    by = getattr(Publication, key)
    rows = await db.execute(
        select(Publication, Chat.title)
        .join(Chat, Chat.id == Publication.chat_id)
        .where(
            Publication.user_id == user_id,
            by.in_(ids),
            Publication.status.in_(ERROR_STATUSES),
            Publication.error_code.is_not(None),
            *(extra or []),
        )
        .ext(postgresql.distinct_on(by))
        .order_by(by, Publication.scheduled_at.desc(), Publication.id.desc())
    )
    return {
        getattr(pub, key): ErrorRef(
            code=pub.error_code, text=pub.error_text, at=pub.scheduled_at, chat_id=pub.chat_id, chat_title=title
        )
        for pub, title in rows
    }


# ---- overview (dashboard) ----


async def overview(db: AsyncSession, scope: Scope) -> OverviewOut:
    accounts_where = [TgAccount.user_id == scope.user_id]
    if scope.account_ids:
        accounts_where.append(TgAccount.id.in_(scope.account_ids))
    if scope.premium is not None:
        accounts_where.append(TgAccount.is_premium.is_(scope.premium))
    by_state: dict[tuple[AccountStatus, bool], int] = {
        (status, bool(premium)): n
        for status, premium, n in await db.execute(
            select(TgAccount.status, TgAccount.is_premium, func.count())
            .where(*accounts_where)
            .group_by(TgAccount.status, TgAccount.is_premium)
        )
    }

    def with_status(status: AccountStatus) -> int:
        return sum(n for (s, _), n in by_state.items() if s == status)

    premium = sum(n for (_, p), n in by_state.items() if p)
    total = sum(by_state.values())
    accounts = AccountsBlock(
        total=total,
        active=with_status(AccountStatus.ACTIVE),
        paused=with_status(AccountStatus.PAUSED),
        dead=with_status(AccountStatus.DEAD),
        disconnected=with_status(AccountStatus.DISCONNECTED),
        premium=premium,
        regular=total - premium,
    )

    campaign_where = [Campaign.user_id == scope.user_id]
    if scope.campaign_ids:
        campaign_where.append(Campaign.id.in_(scope.campaign_ids))
    states = dict(
        (await db.execute(select(Campaign.status, func.count()).where(*campaign_where).group_by(Campaign.status))).all()
    )
    campaigns = CampaignsBlock(
        active=states.get(CampaignStatus.ACTIVE, 0),
        paused=states.get(CampaignStatus.PAUSED, 0),
        draft=states.get(CampaignStatus.DRAFT, 0),
        finished=states.get(CampaignStatus.FINISHED, 0),
    )
    return OverviewOut(
        period=period_out(scope.period),
        totals=await totals(db, scope),
        series=await series(db, scope),
        accounts=accounts,
        campaigns=campaigns,
    )


# ---- accounts ----

_STATUS_RANK = {AccountStatus.DEAD: 0, AccountStatus.DISCONNECTED: 1, AccountStatus.PAUSED: 2, AccountStatus.ACTIVE: 3}


async def account_rows(db: AsyncSession, scope: Scope, accounts: list[TgAccount]) -> list[AccountStatsOut]:
    """Statistics of the given accounts for the scope's period (the scope's account / Premium filters are not reapplied:
    the caller has chosen the accounts)."""
    if not accounts:
        return []
    ids = [a.id for a in accounts]
    period = scope.period
    counts = await totals_by(db, Scope(scope.user_id, period, ids, None, scope.campaign_ids, scope.chat_id),
                             Publication.account_id)  # fmt: skip

    seconds = AccountEvent.data["seconds"].as_integer()
    flood_rows = await db.execute(
        select(
            AccountEvent.account_id,
            func.count(),
            func.coalesce(func.sum(seconds), 0),
            func.max(AccountEvent.created_at),
        )
        .where(
            AccountEvent.account_id.in_(ids),
            AccountEvent.type == AccountEventType.FLOOD_WAIT,
            AccountEvent.created_at >= period.start,
            AccountEvent.created_at < period.end,
        )
        .group_by(AccountEvent.account_id)
    )
    flood = {a: FloodStats(count=n, seconds=int(total or 0), last_at=last) for a, n, total, last in flood_rows}

    threshold = get_settings().exclusion_suggest_threshold
    chat_rows = await db.execute(
        select(
            AccountChat.account_id,
            func.count().filter(AccountChat.is_member.is_(True), AccountChat.is_excluded.is_(False)),
            func.count().filter(AccountChat.is_member.is_(True), AccountChat.is_excluded.is_(True)),
            func.count().filter(
                AccountChat.is_member.is_(True),
                AccountChat.is_excluded.is_(False),
                AccountChat.consecutive_errors >= threshold,
            ),
            func.count().filter(AccountChat.is_member.is_(False)),
        )
        .where(AccountChat.account_id.in_(ids))
        .group_by(AccountChat.account_id)
    )
    chats = {
        a: AccountChatsBlock(active=act, excluded=exc, problem=prob, left=left) for a, act, exc, prob, left in chat_rows
    }
    empty_chats = AccountChatsBlock(active=0, excluded=0, problem=0, left=0)
    last_errors = await _last_errors(db, scope.user_id, "account_id", ids)

    return [
        AccountStatsOut(
            id=a.id,
            name=account_name(a),
            status=a.status,
            paused_until=a.paused_until,
            is_premium=a.is_premium,
            premium_checked_at=a.premium_checked_at,
            last_connected_at=a.last_connected_at,
            totals=counts.get(a.id, make_totals()),
            flood=flood.get(a.id, FloodStats(count=0, seconds=0, last_at=None)),
            chats=chats.get(a.id, empty_chats),
            last_error=last_errors.get(a.id),
        )
        for a in accounts
    ]


def sort_accounts(rows: list[AccountStatsOut], sort: str) -> list[AccountStatsOut]:
    if sort == "name":
        return sorted(rows, key=lambda r: (r.name.lower(), r.id))
    if sort == "sent":
        return sorted(rows, key=lambda r: (-r.totals.sent, r.id))
    if sort == "success_rate":  # the worst first; accounts with nothing sent or failed go last
        return sorted(rows, key=lambda r: (r.totals.success_rate is None, r.totals.success_rate or 0, r.id))
    # "problems": dead / disconnected / paused first, then by the number of failed sends
    return sorted(rows, key=lambda r: (_STATUS_RANK[r.status], -r.totals.failed, r.id))


async def account_detail(db: AsyncSession, scope: Scope, account: TgAccount) -> AccountStatsDetailOut:
    own = Scope(scope.user_id, scope.period, [account.id], None, scope.campaign_ids, scope.chat_id)
    [row] = await account_rows(db, own, [account])

    premium_events = await db.scalars(
        select(AccountEvent)
        .where(AccountEvent.account_id == account.id, AccountEvent.type == AccountEventType.PREMIUM_CHANGED)
        .order_by(AccountEvent.created_at.desc(), AccountEvent.id.desc())
        .limit(20)
    )
    premium_history = [
        PremiumChange(at=e.created_at, is_premium=bool((e.data or {}).get("is_premium"))) for e in premium_events
    ]
    flood_events = [
        FloodEvent(at=e.created_at, seconds=int((e.data or {}).get("seconds") or 0), code=(e.data or {}).get("code"))
        for e in await db.scalars(
            select(AccountEvent)
            .where(
                AccountEvent.account_id == account.id,
                AccountEvent.type == AccountEventType.FLOOD_WAIT,
                AccountEvent.created_at >= scope.period.start,
                AccountEvent.created_at < scope.period.end,
            )
            .order_by(AccountEvent.created_at.desc(), AccountEvent.id.desc())
            .limit(FLOOD_EVENTS_LIMIT)
        )
    ]

    threshold = get_settings().exclusion_suggest_threshold
    link_rows = (
        await db.execute(
            select(AccountChat, Chat)
            .join(Chat, Chat.id == AccountChat.chat_id)
            .where(AccountChat.account_id == account.id)
        )
    ).all()
    by_chat = await totals_by(db, own, Publication.chat_id)
    last_errors = await _last_errors(db, scope.user_id, "chat_id", [c.id for _, c in link_rows],
                                     [Publication.account_id == account.id])  # fmt: skip
    chat_stats = [
        AccountChatStatsOut(
            chat_id=chat.id,
            title=chat.title,
            username=chat.username,
            type=chat.type,
            is_member=link.is_member,
            is_excluded=link.is_excluded,
            excluded_reason=link.excluded_reason,
            can_write=can_send_text(chat.type, link.rights),
            is_problem=link.is_member and not link.is_excluded and (link.consecutive_errors or 0) >= threshold,
            consecutive_errors=link.consecutive_errors or 0,
            write_forbidden_errors=link.write_forbidden_errors or 0,
            totals=by_chat.get(chat.id, make_totals()),
            last_success_at=link.last_success_at,
            last_error_at=link.last_error_at,
            last_error=last_errors.get(chat.id),
        )
        for link, chat in link_rows
    ]
    # Where something is wrong first, then where most failed, then by title.
    chat_stats.sort(key=lambda c: (not c.is_problem, c.is_excluded, -c.totals.failed, c.title.lower()))
    return AccountStatsDetailOut(
        **row.model_dump(),
        period=period_out(scope.period),
        series=await series(db, own),
        premium_history=premium_history,
        flood_events=flood_events,
        errors=await error_groups(db, own),
        chat_stats=chat_stats[:CHAT_ROWS_LIMIT],
        chat_stats_total=len(chat_stats),
    )


# ---- chats ----


def restrictions_of(chat: Chat) -> list[str]:
    banned = chat.default_banned_rights or {}
    return [flag for flag in RESTRICTION_FLAGS if banned.get(flag)]


async def chat_page(
    db: AsyncSession,
    scope: Scope,
    *,
    q: str | None = None,
    types: list[ChatType] | None = None,
    sort: str = "failed",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[ChatStatsOut], int]:
    """Chats the user's accounts are members of, one row per chat, with the numbers of the period.
    `scope.account_ids` / `scope.premium` narrow the accounts whose membership and sends are counted."""
    link_where = [TgAccount.user_id == scope.user_id, AccountChat.is_member.is_(True)]
    if scope.account_ids:
        link_where.append(AccountChat.account_id.in_(scope.account_ids))
    if scope.premium is not None:
        link_where.append(TgAccount.is_premium.is_(scope.premium))
    links = (
        select(
            AccountChat.chat_id.label("chat_id"),
            func.count().label("accounts"),
            func.count().filter(AccountChat.is_excluded.is_(True)).label("excluded"),
            func.count().filter(AccountChat.write_forbidden_errors > 0).label("blocked"),
            func.max(AccountChat.last_success_at).label("last_success_at"),
        )
        .join(TgAccount, TgAccount.id == AccountChat.account_id)
        .where(*link_where)
        .group_by(AccountChat.chat_id)
        .subquery()
    )
    pubs = (
        _publications(
            Publication.chat_id.label("chat_id"),
            *_count_columns(),
            func.count(distinct(Publication.account_id)).filter(Publication.status == S.SENT).label("senders"),
            scope=scope,
        )
        .group_by(Publication.chat_id)
        .subquery()
    )
    failed, sent = func.coalesce(pubs.c.failed, 0), func.coalesce(pubs.c.sent, 0)
    where: list[Any] = []
    if scope.chat_id is not None:
        where.append(Chat.id == scope.chat_id)
    if types:
        where.append(Chat.type.in_(types))
    if q and q.strip():
        needle = q.strip().lower()
        where.append(
            func.lower(Chat.title).contains(needle, autoescape=True)
            | func.lower(func.coalesce(Chat.username, "")).contains(needle, autoescape=True)
        )
    order = {"sent": [sent.desc()], "title": []}.get(sort, [failed.desc()])
    base = select(Chat, links, pubs).join(links, links.c.chat_id == Chat.id).outerjoin(pubs, pubs.c.chat_id == Chat.id)
    rows = (
        await db.execute(
            base.where(*where).order_by(*order, func.lower(Chat.title), Chat.id).limit(limit).offset(offset)
        )
    ).all()
    total = (
        await db.scalar(select(func.count()).select_from(Chat).join(links, links.c.chat_id == Chat.id).where(*where))
    ) or 0

    last_errors = await _last_errors(db, scope.user_id, "chat_id", [r.Chat.id for r in rows])
    items = []
    for row in rows:
        chat: Chat = row.Chat
        items.append(
            ChatStatsOut(
                id=chat.id,
                title=chat.title,
                username=chat.username,
                type=chat.type,
                members_count=chat.members_count,
                slowmode_seconds=chat.slowmode_seconds or 0,
                restrictions=restrictions_of(chat),
                accounts=row.accounts,
                senders=row.senders or 0,
                excluded=row.excluded,
                blocked=row.blocked,
                totals=make_totals(row.sent or 0, row.failed or 0, row.skipped or 0, row.queued or 0),
                last_success_at=row.last_success_at,
                last_error=last_errors.get(chat.id),
            )
        )
    return items, total


async def chat_detail(db: AsyncSession, scope: Scope, chat_id: int) -> ChatStatsDetailOut | None:
    """One chat; None when none of the user's accounts is a member of it (the API answers 404)."""
    own = Scope(scope.user_id, scope.period, scope.account_ids, scope.premium, scope.campaign_ids, chat_id)
    items, _ = await chat_page(db, own, limit=1)
    if not items:
        return None
    threshold = get_settings().exclusion_suggest_threshold
    link_rows = (
        await db.execute(
            select(AccountChat, Chat, TgAccount)
            .join(Chat, Chat.id == AccountChat.chat_id)
            .join(TgAccount, TgAccount.id == AccountChat.account_id)
            .where(AccountChat.chat_id == chat_id, TgAccount.user_id == scope.user_id)
        )
    ).all()
    by_account = await totals_by(db, own, Publication.account_id)
    account_stats = [
        ChatAccountStatsOut(
            account_id=account.id,
            account_name=account_name(account),
            account_status=account.status,
            is_premium=account.is_premium,
            is_member=link.is_member,
            is_excluded=link.is_excluded,
            excluded_reason=link.excluded_reason,
            can_write=can_send_text(chat.type, link.rights),
            is_problem=link.is_member and not link.is_excluded and (link.consecutive_errors or 0) >= threshold,
            consecutive_errors=link.consecutive_errors or 0,
            write_forbidden_errors=link.write_forbidden_errors or 0,
            totals=by_account.get(account.id, make_totals()),
            last_success_at=link.last_success_at,
            last_error_at=link.last_error_at,
        )
        for link, chat, account in link_rows
    ]
    account_stats.sort(key=lambda a: (not a.is_member, not a.is_problem, -a.totals.failed, a.account_name.lower()))
    return ChatStatsDetailOut(
        **items[0].model_dump(),
        period=period_out(scope.period),
        series=await series(db, own),
        errors=await error_groups(db, own),
        account_stats=account_stats,
    )


# ---- campaigns ----


async def campaign_rows(db: AsyncSession, scope: Scope, campaigns: list[Campaign]) -> list[CampaignStatsOut]:
    counts = await totals_by(db, scope, Publication.campaign_id) if campaigns else {}
    return [
        CampaignStatsOut(
            id=c.id,
            name=c.name,
            status=c.status,
            schedule_type=c.schedule_type,
            next_run_at=c.next_run_at,
            last_run_at=c.last_run_at,
            totals=counts.get(c.id, make_totals()),
        )
        for c in campaigns
    ]


def upcoming_runs(campaign: Campaign, now: datetime | None = None) -> list[datetime]:
    """The next runs by the schedule, starting with the one the planner already holds. Only for an active campaign."""
    if campaign.status != CampaignStatus.ACTIVE or campaign.next_run_at is None:
        return []
    runs = [campaign.next_run_at]
    if campaign.schedule_type == ScheduleType.ONCE:
        return runs
    try:
        while len(runs) < NEXT_RUNS:
            following = next_run(
                campaign.schedule_type,
                runs[-1],
                interval_seconds=campaign.interval_seconds,
                cron=campaign.cron,
                timezone=campaign.timezone or "UTC",
                starts_at=campaign.starts_at,
                ends_at=campaign.ends_at,
                last_run_at=runs[-1],
            )
            if following is None or following <= runs[-1]:
                break
            runs.append(following)
    except ScheduleError:
        pass
    return runs


async def campaign_detail(db: AsyncSession, scope: Scope, campaign: Campaign) -> CampaignStatsDetailOut:
    own = Scope(scope.user_id, scope.period, scope.account_ids, scope.premium, [campaign.id], scope.chat_id)
    [row] = await campaign_rows(db, own, [campaign])

    everything = (
        await db.execute(
            select(*_count_columns()).where(
                Publication.user_id == scope.user_id, Publication.campaign_id == campaign.id
            )
        )
    ).one()
    finished = everything.sent + everything.failed + everything.skipped
    planned = finished + everything.queued
    progress = CampaignProgress(
        planned=planned,
        sent=everything.sent,
        failed=everything.failed,
        skipped=everything.skipped,
        queued=everything.queued,
        percent_done=round(finished * 100 / planned, 1) if planned else None,
    )

    chat_rows = await db.execute(
        _publications(Chat.id, Chat.title, Chat.type, *_count_columns(), func.max(Publication.scheduled_at), scope=own)
        .join(Chat, Chat.id == Publication.chat_id)
        .group_by(Chat.id)
        .order_by(func.count().filter(Publication.status == S.FAILED).desc(), func.lower(Chat.title))
        .limit(CAMPAIGN_ROWS_LIMIT)
    )
    by_chat = [
        CampaignChatStats(chat_id=r[0], title=r[1], type=r[2], totals=make_totals(r[3], r[4], r[5], r[6]), last_at=r[7])
        for r in chat_rows
    ]
    account_rows_ = await db.execute(
        _publications(TgAccount, *_count_columns(), scope=own)
        .group_by(TgAccount.id)
        .order_by(func.count().filter(Publication.status == S.FAILED).desc(), TgAccount.id)
        .limit(CAMPAIGN_ROWS_LIMIT)
    )
    by_account = [
        CampaignAccountStats(
            account_id=r[0].id,
            account_name=account_name(r[0]),
            is_premium=r[0].is_premium,
            totals=make_totals(r[1], r[2], r[3], r[4]),
        )
        for r in account_rows_
    ]
    return CampaignStatsDetailOut(
        **row.model_dump(),
        period=period_out(scope.period),
        progress=progress,
        series=await series(db, own),
        by_chat=by_chat,
        by_account=by_account,
        errors=await error_groups(db, own),
        next_runs=upcoming_runs(campaign),
        skipped_last_run=int((campaign.last_run_result or {}).get("skipped_total") or 0),
    )


# ---- helpers for the API ----


async def own_accounts(db: AsyncSession, scope: Scope) -> list[TgAccount]:
    """The user's accounts that pass the scope's account and Premium filters."""
    where = [TgAccount.user_id == scope.user_id]
    if scope.account_ids:
        where.append(TgAccount.id.in_(scope.account_ids))
    if scope.premium is not None:
        where.append(TgAccount.is_premium.is_(scope.premium))
    return list(await db.scalars(select(TgAccount).where(*where).order_by(TgAccount.id)))
