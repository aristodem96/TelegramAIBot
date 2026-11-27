"""Global statistics for the service owner (docs/modules/admin.md, section 1): counted live from the tables over the
last N days up to now (UTC). Nothing here changes data."""

import contextlib
from datetime import UTC, date, datetime, timedelta
from typing import Any

from arq.constants import in_progress_key_prefix, job_key_prefix
from arq.jobs import deserialize_job
from sqlalchemy import Date, and_, cast, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.naming import account_name
from app.core.config import get_settings
from app.models import (
    AccountChat,
    AiUsage,
    Campaign,
    CampaignRecipient,
    DiscoverySearch,
    GroupCollection,
    InteractionMember,
    JoinItem,
    OwnerTaskItem,
    Payment,
    Plan,
    Problem,
    ProfileItem,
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
    ConnectedAccount,
    ConnectedAccounts,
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
    QueueJob,
    QueueJobs,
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
from app.workers import queues

S = PublicationStatus
TOP = 10
OVERDUE = timedelta(minutes=5)
OWNER_LOCK_PATTERN = "tg:account_owner:*"  # one per account a worker holds a connection for


# Revenue is counted in USDT: a card payment (UAH / RUB, ADR-057) counts as the plan's USDT price it was made for.
_USDT = func.coalesce(Payment.amount_usdt, Payment.amount)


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
        await db.execute(select(func.count(), func.coalesce(func.sum(_USDT), 0)).where(paid_in_period))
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
                select(Payment.plan_id, func.sum(_USDT)).where(paid_in_period).group_by(literal_column("1"))
            )
        ).all()
    }
    plans = list(await db.scalars(select(Plan).order_by(Plan.sort_order, Plan.id)))
    per_day = {
        d: float(total)
        for d, total in (
            await db.execute(
                select(_day(Payment.paid_at), func.sum(_USDT)).where(paid_in_period).group_by(literal_column("1"))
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
    limited = await db.scalar(
        select(func.count()).select_from(TgAccount).where(TgAccount.spam_status.in_(["limited", "blocked"]))
    )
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
    alive = processes_alive = queue = clients = None
    try:
        names = queues.all_queues()  # one per worker process (ADR-068)
        processes_alive = sum([bool(await redis.exists(f"{name}:health-check")) for name in names])
        alive = processes_alive == len(names)
        queue = sum([int(await redis.zcard(name)) for name in names])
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
        worker_processes=queues.shards(),
        worker_processes_alive=processes_alive,
        queue_length=queue,
        connected_clients=clients,
        overdue_sends=overdue,
        service_errors_24h=errors,
        open_problems=[OpenProblems(type=t.value, count=n) for t, n in problems],
        maintenance=await maintenance_on(db),
    )


# ---- system: what is behind the queue and the connected accounts ----

QUEUE_LIST_LIMIT = 200
_ACCOUNT_ARG = {  # the first argument is the account id
    "sync_chats",
    "account_refresh",
    "spam_check",
    "leave_chat",
    "leave_folder",
    "auto_reply_scan",
    "backup_session_create",
    "backup_session_check",
    "backup_session_drop",
    "session_failover",
    "freeze_check",
    "folder_link",
    "folder_share_owner",
    "folder_share_pull",
    "account_photos_clear",
    "account_privacy",
}
_ACCOUNT_SECOND = {"chat_activity_account"}  # (check id, account id)
_ACCOUNT_OF: dict[str, tuple[type, str]] = {  # the first argument is a row; the column holds its account
    "publish": (Publication, "account_id"),
    "direct_send": (CampaignRecipient, "account_id"),
    "join": (JoinItem, "account_id"),
    "owner_task_item": (OwnerTaskItem, "account_id"),
    "interaction_step": (InteractionMember, "account_id"),
    "profile_apply": (ProfileItem, "account_id"),
    "discovery_search": (DiscoverySearch, "account_id"),  # a topic search runs with one account of the user
    "collection_step": (GroupCollection, "lead_account_id"),  # folders are built by the lead account
}


def _short(value: Any) -> str:
    text = repr(value) if not isinstance(value, str) else value
    return text if len(text) <= 60 else f"{text[:57]}..."


def _owner_label(user: User | None) -> str | None:
    if user is None:
        return None
    return user.email or (f"@{user.username}" if user.username else f"#{user.id}")


def _ms(value: float | int | None) -> datetime | None:
    return datetime.fromtimestamp(value / 1000, UTC) if value else None


async def _accounts_with_owners(db: AsyncSession, ids: set[int]) -> dict[int, tuple[TgAccount, User | None]]:
    if not ids:
        return {}
    rows = await db.execute(
        select(TgAccount, User).outerjoin(User, User.id == TgAccount.user_id).where(TgAccount.id.in_(ids))
    )
    return {a.id: (a, u) for a, u in rows.all()}


async def _job_account_ids(db: AsyncSession, jobs: list[tuple[str, list[Any]]]) -> list[int | None]:
    """The account behind each (function, args) pair, where it can be told."""
    wanted: dict[tuple[type, str], set[int]] = {}
    for function, args in jobs:
        source = _ACCOUNT_OF.get(function)
        if source is not None and args and isinstance(args[0], int):
            wanted.setdefault(source, set()).add(args[0])
    owners: dict[tuple[type, str], dict[int, int]] = {}
    for (model, column), ids in wanted.items():
        rows = await db.execute(select(model.id, getattr(model, column)).where(model.id.in_(ids)))
        owners[(model, column)] = dict(rows.all())
    result: list[int | None] = []
    for function, args in jobs:
        first = args[0] if args and isinstance(args[0], int) else None
        if function in _ACCOUNT_ARG:
            result.append(first)
        elif function in _ACCOUNT_SECOND:
            result.append(args[1] if len(args) > 1 and isinstance(args[1], int) else None)
        elif function in _ACCOUNT_OF and first is not None:
            result.append(owners.get(_ACCOUNT_OF[function], {}).get(first))
        else:
            result.append(None)
    return result


async def queue_jobs(db: AsyncSession, redis: Any, now: datetime | None = None) -> QueueJobs:
    """The jobs in the worker queues now (one per worker process, ADR-068): what they do, for which account and whose,
    running or waiting."""
    now = now or datetime.now(UTC)
    try:
        total = 0
        entries: list[tuple[Any, float, int]] = []  # (job id, score, process)
        for process, name in enumerate(queues.all_queues()):
            total += int(await redis.zcard(name))
            rows = await redis.zrange(name, 0, QUEUE_LIST_LIMIT - 1, withscores=True)
            entries += [(job_id, score, process) for job_id, score in rows]
        entries = sorted(entries, key=lambda e: e[1])[:QUEUE_LIST_LIMIT]
        ids = [i.decode() if isinstance(i, bytes) else str(i) for i, _, _ in entries]
        raw = await redis.mget([job_key_prefix + i for i in ids]) if ids else []
        running = [bool(await redis.exists(in_progress_key_prefix + i)) for i in ids]
    except Exception:  # noqa: BLE001 - Redis down: the dialog says "unknown"
        return QueueJobs(total=None, jobs=[])

    parsed: list[tuple[str, list[Any], Any]] = []
    for job_id, data in zip(ids, raw, strict=True):
        definition = None
        if data:
            with contextlib.suppress(Exception):  # a job of another code version: show its id only
                definition = deserialize_job(data)
        function = definition.function if definition else job_id.split(":", 1)[0]
        parsed.append((function, list(definition.args) if definition else [], definition))
    accounts = await _job_account_ids(db, [(f, a) for f, a, _ in parsed])
    known = await _accounts_with_owners(db, {a for a in accounts if a is not None})

    jobs: list[QueueJob] = []
    now_ms = now.timestamp() * 1000
    for (job_id, score, process), (function, args, definition), is_running, account_id in zip(
        entries, parsed, running, accounts, strict=True
    ):
        account, user = known.get(account_id, (None, None)) if account_id is not None else (None, None)
        state = "running" if is_running else ("scheduled" if score > now_ms + 1000 else "waiting")
        kwargs = definition.kwargs if definition else {}
        jobs.append(
            QueueJob(
                id=job_id.decode() if isinstance(job_id, bytes) else str(job_id),
                function=function,
                args=[_short(a) for a in args] + [f"{k}={_short(v)}" for k, v in kwargs.items()],
                state=state,
                run_at=_ms(score),
                enqueued_at=definition.enqueue_time if definition else None,
                tries=definition.job_try if definition else None,
                account_id=account_id,
                account_name=account_name(account) if account else None,
                user_id=account.user_id if account else None,
                owner=_owner_label(user),
                process=process,
            )
        )
    order = {"running": 0, "waiting": 1, "scheduled": 2}
    jobs.sort(key=lambda j: (order[j.state], j.run_at or now))
    return QueueJobs(total=total, jobs=jobs)


async def connected_accounts(db: AsyncSession, redis: Any) -> ConnectedAccounts:
    """The accounts a worker holds a Telegram connection for, with their owners and their jobs in the queue."""
    try:
        keys = [k async for k in redis.scan_iter(match=OWNER_LOCK_PATTERN)]
        holders = await redis.mget(keys) if keys else []
        ttls = [await redis.pttl(k) for k in keys]
    except Exception:  # noqa: BLE001 - Redis down
        return ConnectedAccounts(total=None, accounts=[])
    ids: list[int] = []
    for key in keys:
        text = key.decode() if isinstance(key, bytes) else str(key)
        ids.append(int(text.rsplit(":", 1)[1]))
    known = await _accounts_with_owners(db, set(ids))

    queue = await queue_jobs(db, redis)
    per_account: dict[int, list[str]] = {}
    for job in queue.jobs:
        if job.account_id is not None:
            per_account.setdefault(job.account_id, []).append(job.function)

    accounts = []
    for account_id, holder, ttl in zip(ids, holders, ttls, strict=True):
        account, user = known.get(account_id, (None, None))
        accounts.append(
            ConnectedAccount(
                account_id=account_id,
                name=account_name(account) if account else None,
                phone=account.phone if account else None,
                username=account.username if account else None,
                status=account.status if account else None,
                is_premium=bool(account and account.is_premium),
                user_id=account.user_id if account else None,
                owner=_owner_label(user),
                worker=holder.decode(errors="replace") if isinstance(holder, bytes) else holder,
                process=queues.shard_of(account_id),
                lock_expires_in=round(ttl / 1000) if ttl and ttl > 0 else None,
                jobs=per_account.get(account_id, []),
            )
        )
    accounts.sort(key=lambda a: (a.owner or "", a.account_id))
    return ConnectedAccounts(total=len(accounts), accounts=accounts)
