"""Global statistics for the service owner (docs/modules/admin.md, section 1): counted live from the tables over the
last N days up to now (UTC). Nothing here changes data."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Date, and_, cast, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.naming import account_name
from app.core.config import get_settings
from app.models import (
    AccountChat,
    AiUsage,
    Campaign,
    Payment,
    Plan,
    Problem,
    Publication,
    Subscription,
    TgAccount,
    User,
)
from app.models.enums import (
    CampaignStatus,
    PaymentStatus,
    PublicationStatus,
    SubscriptionState,
    UserRole,
    UserStatus,
)
from app.schemas.admin_stats import (
    AiDayCost,
    AiKindCount,
    AiStats,
    AiUser,
    DayAmount,
    DayCount,
    ErrorAccount,
    ErrorCodeCount,
    ErrorsStats,
    ErrorUser,
    FinanceStats,
    OpenProblems,
    PaymentRow,
    PlanShare,
    SendsDay,
    StateCount,
    StatsPeriod,
    StatusCount,
    SystemStats,
    TelegramStats,
    UsersStats,
)
from app.services.admin.users import state_filter
from app.services.settings import maintenance_on

S = PublicationStatus
TOP = 10
OVERDUE = timedelta(minutes=5)
ARQ_QUEUE = "arq:queue"  # arq's default queue name; its worker also writes `<queue>:health-check`
OWNER_LOCK_PATTERN = "tg:account_owner:*"  # one per account a worker holds a connection for


def period_of(days: int, now: datetime | None = None) -> StatsPeriod:
    now = now or datetime.now(UTC)
    return StatsPeriod(start=now - timedelta(days=days), end=now, days=days)


def _day(column):
    """The UTC calendar day of a timestamp column."""
    return cast(func.timezone("UTC", column), Date)


def _days(period: StatsPeriod) -> list[date]:
    first, last = period.start.astimezone(UTC).date(), period.end.astimezone(UTC).date()
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


async def _emails(db: AsyncSession, ids: set[int]) -> dict[int, str | None]:
    if not ids:
        return {}
    return {i: e for i, e in (await db.execute(select(User.id, User.email).where(User.id.in_(ids))))}


# ---- users ----


async def users_stats(db: AsyncSession, period: StatsPeriod) -> UsersStats:
    async def count(*where) -> int:
        return await db.scalar(select(func.count()).select_from(User).where(*where)) or 0

    async def active(since: datetime) -> int:
        return (
            await db.scalar(
                select(func.count(func.distinct(Publication.user_id))).where(
                    Publication.status == S.SENT, Publication.scheduled_at >= since
                )
            )
            or 0
        )

    states = []
    for state in SubscriptionState:
        n = await db.scalar(
            select(func.count(User.id))
            .select_from(User)
            .outerjoin(Subscription, Subscription.user_id == User.id)
            .where(state_filter(state, period.end))
        )
        states.append(StateCount(state=state, users=n or 0))
    per_day = dict(
        (
            await db.execute(
                select(_day(User.created_at), func.count())
                .where(User.created_at >= period.start, User.created_at < period.end)
                .group_by(literal_column("1"))
            )
        ).all()
    )
    return UsersStats(
        period=period,
        total=await count(),
        new=await count(User.created_at >= period.start, User.created_at < period.end),
        blocked=await count(User.status == UserStatus.BLOCKED),
        active_24h=await active(period.end - timedelta(hours=24)),
        active_7d=await active(period.end - timedelta(days=7)),
        subscriptions=states,
        registrations=[DayCount(day=d, count=per_day.get(d, 0)) for d in _days(period)],
    )


# ---- finance ----


async def finance_stats(db: AsyncSession, period: StatsPeriod) -> FinanceStats:
    # Admins and the owner use the service for free: their subscriptions and payments are not the business.
    ordinary = select(User.id).where(User.role == UserRole.USER)
    paid_in_period = and_(
        Payment.status == PaymentStatus.PAID,
        Payment.paid_at >= period.start,
        Payment.paid_at < period.end,
        Payment.user_id.in_(ordinary),
    )
    paid_count, paid_total = (
        await db.execute(select(func.count(), func.coalesce(func.sum(Payment.amount), 0)).where(paid_in_period))
    ).one()

    first_paid = (
        select(Payment.user_id, func.min(Payment.paid_at).label("first"))
        .where(Payment.status == PaymentStatus.PAID, Payment.user_id.in_(ordinary))
        .group_by(Payment.user_id)
        .subquery()
    )
    new_payers = (
        await db.scalar(
            select(func.count()).select_from(first_paid).where(first_paid.c.first >= period.start,
                                                               first_paid.c.first < period.end)
        )
        or 0
    )  # fmt: skip
    renewals = (
        await db.scalar(
            select(func.count())
            .select_from(Payment)
            .join(first_paid, first_paid.c.user_id == Payment.user_id)
            .where(paid_in_period, first_paid.c.first < period.start)
        )
        or 0
    )

    running = and_(
        Subscription.is_trial.is_(False), Subscription.active_until > period.end, Subscription.user_id.in_(ordinary)
    )
    mrr = await db.scalar(
        select(func.coalesce(func.sum(Plan.price_usdt * 30 / Plan.period_days), 0))
        .select_from(Subscription)
        .join(Plan, Plan.id == Subscription.plan_id)
        .where(running)
    )
    grace = timedelta(days=get_settings().billing_grace_days)
    churned = (
        await db.scalar(
            select(func.count())
            .select_from(Subscription)
            .where(
                Subscription.is_trial.is_(False),
                Subscription.user_id.in_(ordinary),
                Subscription.active_until + grace >= period.start,
                Subscription.active_until + grace < period.end,
            )
        )
        or 0
    )

    subscribers = {
        pid: n
        for pid, n in (
            await db.execute(select(Subscription.plan_id, func.count()).where(running).group_by(Subscription.plan_id))
        ).all()
    }
    revenue_by_plan = {
        pid: float(total)
        for pid, total in (
            await db.execute(
                select(Payment.plan_id, func.sum(Payment.amount)).where(paid_in_period).group_by(literal_column("1"))
            )
        ).all()
    }
    plans = list(await db.scalars(select(Plan).order_by(Plan.sort_order, Plan.id)))
    per_day = {
        d: float(total)
        for d, total in (
            await db.execute(
                select(_day(Payment.paid_at), func.sum(Payment.amount))
                .where(paid_in_period)
                .group_by(literal_column("1"))
            )
        ).all()
    }
    recent = (
        await db.execute(
            select(Payment, Plan.code, User.email)
            .join(Plan, Plan.id == Payment.plan_id)
            .join(User, User.id == Payment.user_id)
            .where(Payment.user_id.in_(ordinary))
            .order_by(Payment.id.desc())
            .limit(20)
        )
    ).all()
    return FinanceStats(
        period=period,
        currency="USDT",
        paid_count=paid_count,
        paid_total=float(paid_total),
        mrr=round(float(mrr or 0), 2),
        new_payers=new_payers,
        renewals=renewals,
        churned=churned,
        by_plan=[
            PlanShare(
                code=p.code,
                name=p.name,
                subscribers=subscribers.get(p.id, 0),
                revenue=revenue_by_plan.get(p.id, 0.0),
            )
            for p in plans
        ],
        revenue=[DayAmount(day=d, amount=per_day.get(d, 0.0)) for d in _days(period)],
        recent=[
            PaymentRow(
                id=p.id,
                user_id=p.user_id,
                user_email=email,
                plan_code=code,
                amount=float(p.amount),
                currency=p.currency,
                status=p.status,
                created_at=p.created_at,
                paid_at=p.paid_at,
            )
            for p, code, email in recent
        ],
    )


# ---- Telegram ----


async def telegram_stats(db: AsyncSession, period: StatsPeriod) -> TelegramStats:
    in_period = (Publication.scheduled_at >= period.start, Publication.scheduled_at < period.end)

    by_status = [
        StatusCount(status=s.value, count=n)
        for s, n in (await db.execute(select(TgAccount.status, func.count()).group_by(TgAccount.status))).all()
    ]
    accounts = sum(item.count for item in by_status)
    premium = await db.scalar(select(func.count()).select_from(TgAccount).where(TgAccount.is_premium.is_(True)))
    limited = await db.scalar(select(func.count()).select_from(TgAccount).where(TgAccount.spam_status == "limited"))
    chats = await db.scalar(
        select(func.count(func.distinct(AccountChat.chat_id))).where(
            AccountChat.is_member.is_(True), AccountChat.is_excluded.is_(False)
        )
    )
    campaigns = await db.scalar(
        select(func.count()).select_from(Campaign).where(Campaign.status == CampaignStatus.ACTIVE)
    )
    sends = {
        s: n
        for s, n in (
            await db.execute(select(Publication.status, func.count()).where(*in_period).group_by(literal_column("1")))
        )
    }
    sent, failed = sends.get(S.SENT, 0), sends.get(S.FAILED, 0)
    per_day: dict[date, dict[PublicationStatus, int]] = {}
    for d, s, n in await db.execute(
        select(_day(Publication.scheduled_at), Publication.status, func.count())
        .where(*in_period, Publication.status.in_([S.SENT, S.FAILED]))
        .group_by(literal_column("1"), literal_column("2"))
    ):
        per_day.setdefault(d, {})[s] = n
    return TelegramStats(
        period=period,
        accounts=accounts,
        by_status=by_status,
        premium=premium or 0,
        spam_limited=limited or 0,
        chats_in_pool=chats or 0,
        active_campaigns=campaigns or 0,
        sends=[StatusCount(status=s.value, count=n) for s, n in sends.items()],
        success_rate=round(sent * 100 / (sent + failed), 1) if sent + failed else None,
        per_day=round(sent / max(period.days, 1), 1),
        series=[
            SendsDay(day=d, sent=per_day.get(d, {}).get(S.SENT, 0), failed=per_day.get(d, {}).get(S.FAILED, 0))
            for d in _days(period)
        ],
    )


# ---- errors ----


async def errors_stats(db: AsyncSession, period: StatsPeriod) -> ErrorsStats:
    where = (Publication.scheduled_at >= period.start, Publication.scheduled_at < period.end)
    failed = Publication.status == S.FAILED
    total = await db.scalar(select(func.count()).select_from(Publication).where(*where, failed)) or 0
    codes = (
        await db.execute(
            select(Publication.error_code, func.count().label("n"))
            .where(*where, failed, Publication.error_code.is_not(None))
            .group_by(Publication.error_code)
            .order_by(func.count().desc())
            .limit(TOP)
        )
    ).all()
    users = (
        await db.execute(
            select(Publication.user_id, func.count().label("n"))
            .where(*where, failed)
            .group_by(Publication.user_id)
            .order_by(func.count().desc())
            .limit(TOP)
        )
    ).all()
    user_ids = {uid for uid, _ in users}
    sent = {
        uid: n
        for uid, n in (
            await db.execute(
                select(Publication.user_id, func.count())
                .where(*where, Publication.status == S.SENT, Publication.user_id.in_(user_ids))
                .group_by(Publication.user_id)
            )
        ).all()
    }
    accounts = (
        await db.execute(
            select(TgAccount, func.count().label("n"))
            .join(Publication, Publication.account_id == TgAccount.id)
            .where(*where, failed)
            .group_by(TgAccount.id)
            .order_by(func.count().desc())
            .limit(TOP)
        )
    ).all()
    emails = await _emails(db, user_ids | {a.user_id for a, _ in accounts})
    return ErrorsStats(
        period=period,
        failed=total,
        top_codes=[ErrorCodeCount(code=c, count=n) for c, n in codes],
        top_users=[ErrorUser(user_id=uid, email=emails.get(uid), failed=n, sent=sent.get(uid, 0)) for uid, n in users],
        top_accounts=[
            ErrorAccount(account_id=a.id, name=account_name(a), user_id=a.user_id, owner_email=emails.get(a.user_id),
                         failed=n)
            for a, n in accounts
        ],
    )  # fmt: skip


# ---- AI ----


def ai_cost(input_tokens: int, output_tokens: int, cache_read: int, cache_write: int) -> float:
    """Estimated USD for the tokens, from the configured per-million prices (`AI_PRICE_*`)."""
    s = get_settings()
    return (
        input_tokens * s.ai_price_input_per_mtok
        + output_tokens * s.ai_price_output_per_mtok
        + cache_read * s.ai_price_cache_read_per_mtok
        + cache_write * s.ai_price_cache_write_per_mtok
    ) / 1_000_000


def _sums() -> tuple[Any, ...]:
    return (
        func.count(),
        func.coalesce(func.sum(AiUsage.input_tokens), 0),
        func.coalesce(func.sum(AiUsage.output_tokens), 0),
        func.coalesce(func.sum(AiUsage.cache_read_tokens), 0),
        func.coalesce(func.sum(AiUsage.cache_write_tokens), 0),
    )


async def ai_stats(db: AsyncSession, period: StatsPeriod) -> AiStats:
    where = (AiUsage.created_at >= period.start, AiUsage.created_at < period.end)
    requests, tin, tout, cread, cwrite = (await db.execute(select(*_sums()).where(*where))).one()
    kinds = (
        await db.execute(
            select(AiUsage.kind, func.count()).where(*where).group_by(AiUsage.kind).order_by(func.count().desc())
        )
    ).all()
    per_user = (await db.execute(select(AiUsage.user_id, *_sums()).where(*where).group_by(AiUsage.user_id))).all()
    ranked = sorted(
        ((uid, n, i + o + r + w, ai_cost(i, o, r, w)) for uid, n, i, o, r, w in per_user), key=lambda row: -row[3]
    )[:TOP]
    emails = await _emails(db, {uid for uid, *_ in ranked})
    per_day = {
        d: (n, ai_cost(i, o, r, w))
        for d, n, i, o, r, w in (
            await db.execute(select(_day(AiUsage.created_at), *_sums()).where(*where).group_by(literal_column("1")))
        )
    }
    return AiStats(
        period=period,
        model=get_settings().ai_model,
        requests=requests,
        input_tokens=tin,
        output_tokens=tout,
        cache_read_tokens=cread,
        cache_write_tokens=cwrite,
        cost=round(ai_cost(tin, tout, cread, cwrite), 4),
        by_kind=[AiKindCount(kind=k, requests=n) for k, n in kinds],
        top_users=[
            AiUser(user_id=uid, email=emails.get(uid), requests=n, tokens=tokens, cost=round(cost, 4))
            for uid, n, tokens, cost in ranked
        ],
        series=[
            AiDayCost(day=d, requests=per_day.get(d, (0, 0.0))[0], cost=round(per_day.get(d, (0, 0.0))[1], 4))
            for d in _days(period)
        ],
    )


# ---- system ----


async def system_stats(db: AsyncSession, redis: Any, now: datetime | None = None) -> SystemStats:
    now = now or datetime.now(UTC)
    alive = queue = clients = None
    try:
        alive = bool(await redis.exists(f"{ARQ_QUEUE}:health-check"))
        queue = int(await redis.zcard(ARQ_QUEUE))
        clients = sum([1 async for _ in redis.scan_iter(match=OWNER_LOCK_PATTERN)])
    except Exception:  # noqa: BLE001 - Redis down: the page shows "unknown", the rest still works
        pass
    overdue = (
        await db.scalar(
            select(func.count()).select_from(Publication).where(
                Publication.status.in_([S.PENDING, S.RETRY]), Publication.scheduled_at < now - OVERDUE
            )
        )
        or 0
    )  # fmt: skip
    errors = (
        await db.scalar(
            select(func.count()).select_from(Publication).where(
                Publication.status == S.FAILED,
                Publication.scheduled_at >= now - timedelta(hours=24),
                Publication.error_code.like(r"TG\_%", escape="\\"),
            )
        )
        or 0
    )  # fmt: skip
    problems = (
        await db.execute(select(Problem.type, func.count()).where(Problem.resolved_at.is_(None)).group_by(Problem.type))
    ).all()
    return SystemStats(
        worker_alive=alive,
        queue_length=queue,
        connected_clients=clients,
        overdue_sends=overdue,
        service_errors_24h=errors,
        open_problems=[OpenProblems(type=t.value, count=n) for t, n in problems],
        maintenance=await maintenance_on(db),
    )
