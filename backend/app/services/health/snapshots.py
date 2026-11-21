"""Daily snapshots of the accounts for the health rating, and their labels 7 days later (ADR-063).

A snapshot is the numbers of an account on a UTC day (the latest computation of the day is kept) with the risk the
model gave it. Seven days on, it gets its label: did a serious incident come in the week after. Those labelled days are
what the model learns from (stage 2). Every number comes from what the service stores already (ADR-050)."""

import math
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import Integer, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountEvent, AccountHealthDay, Publication, TgAccount
from app.models.enums import AccountEventType, AccountStatus, PublicationStatus
from app.services.analytics.limits import incidents_from_events, load_timelines
from app.services.analytics.period import Period
from app.services.health.model import Model, rating_of, reasons, transform
from app.services.health.pace import advice, pace_for, safe_pace
from app.services.health.training import active_model

SERIOUS = {"peer_flood", "spam_limited", "spam_blocked", "dead"}  # a short FloodWait is not an incident (ADR-063)
HORIZON = timedelta(days=7)  # the label looks this far ahead
HISTORY = timedelta(days=90)
SENDS = ("message", "comment", "direct")
INCIDENT_EVENTS = [AccountEventType.FLOOD_WAIT, AccountEventType.SPAM_CHECK, AccountEventType.STATUS_CHANGED]


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


OWN_PRIOR = 30  # labelled days of an account before its own history weighs as much as the model
OWN_LIMIT = 1.5  # the most its own history moves the log-odds


async def own_offsets(db: AsyncSession, ids: list[int], now: datetime) -> dict[int, float]:
    """Per account: how much more (or less) often incidents came than the model expected, on the log-odds scale,
    shrunk toward 0 while its history is short (ADR-063). Some accounts are simply tougher or weaker than they look."""
    if not ids:
        return {}
    rows = await db.execute(
        select(
            AccountHealthDay.account_id,
            func.count(),
            func.sum(AccountHealthDay.label.cast(Integer)),
            func.sum(AccountHealthDay.risk),
        )
        .where(
            AccountHealthDay.account_id.in_(ids),
            AccountHealthDay.label.is_not(None),
            AccountHealthDay.day >= (now - HISTORY).date(),
        )
        .group_by(AccountHealthDay.account_id)
    )
    out = {}
    for account_id, n, k, expected in rows:
        ratio = math.log((float(k or 0) + 0.5) / (float(expected or 0) + 0.5))
        out[account_id] = max(-OWN_LIMIT, min(OWN_LIMIT, ratio * n / (n + OWN_PRIOR)))
    return out


async def _incident_times(db: AsyncSession, ids: list[int], start: datetime, end: datetime) -> dict[int, list]:
    events = list(
        await db.scalars(
            select(AccountEvent).where(
                AccountEvent.account_id.in_(ids),
                AccountEvent.type.in_(INCIDENT_EVENTS),
                AccountEvent.created_at >= start,
                AccountEvent.created_at < end,
            )
        )
    )
    by_account: dict[int, list[AccountEvent]] = defaultdict(list)
    for event in events:
        by_account[event.account_id].append(event)
    return {a: [i for i in incidents_from_events(items) if i.kind in SERIOUS] for a, items in by_account.items()}


async def features_of(db: AsyncSession, accounts: list[TgAccount], now: datetime) -> dict[int, dict[str, float]]:
    """The raw numbers of each account at `now` (only numbers: nothing personal goes into the model)."""
    ids = [a.id for a in accounts]
    if not ids:
        return {}
    timelines, flood_incidents = await load_timelines(db, accounts, Period(now - timedelta(days=7), now, "UTC", "day"))
    serious = await _incident_times(db, ids, now - HISTORY, now)
    photos = set(await db.scalars(select(TgAccount.id).where(TgAccount.id.in_(ids), TgAccount.avatar.is_not(None))))
    week = now - timedelta(days=7)
    sent_failed: dict[int, dict[str, int]] = defaultdict(dict)
    for account_id, status, n in await db.execute(
        select(Publication.account_id, Publication.status, func.count())
        .where(
            Publication.account_id.in_(ids),
            Publication.status.in_([PublicationStatus.SENT, PublicationStatus.FAILED]),
            Publication.scheduled_at >= week,
            Publication.scheduled_at < now,
        )
        .group_by(Publication.account_id, Publication.status)
    ):
        sent_failed[account_id][status.value] = n
    activity = dict(
        (
            await db.execute(
                select(AccountEvent.account_id, func.count())
                .where(
                    AccountEvent.account_id.in_(ids),
                    AccountEvent.type == AccountEventType.ACTIVITY,
                    AccountEvent.created_at >= week,
                )
                .group_by(AccountEvent.account_id)
            )
        ).all()
    )
    out = {}
    for account in accounts:
        line = timelines[account.id]
        day, seven = line.amounts(now, timedelta(days=1)), line.amounts(now, timedelta(days=7))
        floods = [i for i in flood_incidents.get(account.id, []) if i.kind == "flood_wait" and i.at >= week]
        incidents = serious.get(account.id, [])
        last = max((i.at for i in incidents), default=None)
        out[account.id] = {
            "days_in_service": max((now - _utc(account.created_at)).days, 0),
            "premium": float(bool(account.is_premium)),
            "has_username": float(bool(account.username)),
            "has_photo": float(account.id in photos),
            "has_bio": float(bool(account.bio)),
            "country_mismatch": float(
                bool(account.phone_country and account.login_country_code)
                and account.phone_country != account.login_country_code
            ),
            "has_proxy": float(account.proxy_enc is not None),
            "has_backup": float(account.backup_session_enc is not None),
            "sends_1d": sum(day[a] for a in SENDS),
            "sends_7d": sum(seven[a] for a in SENDS),
            "joins_1d": day["join"],
            "joins_7d": seven["join"],
            "leaves_7d": seven["leave"],
            "dialogs_7d": seven["dialog"],
            "activity_7d": activity.get(account.id, 0),
            "sent_7d": sent_failed[account.id].get("sent", 0),
            "failed_7d": sent_failed[account.id].get("failed", 0),
            "flood_waits_7d": len(floods),
            "flood_seconds_7d": sum(i.seconds or 0 for i in floods),
            "days_since_incident": (now - last).days if last else -1,
            "incidents_30d": sum(1 for i in incidents if i.at >= now - timedelta(days=30)),
            "incidents_90d": len(incidents),
        }
    return out


async def take_snapshots(db: AsyncSession, now: datetime | None = None, model: Model | None = None) -> int:
    """Rate every living account and keep today's snapshot (replacing an earlier one of the day). A dead account is
    rated 0 without a snapshot: its death is the label of its earlier days. Caller commits. Returns how many."""
    now = now or datetime.now(UTC)
    model = model or await active_model(db)
    accounts = list(
        await db.scalars(
            select(TgAccount).where(TgAccount.status.not_in([AccountStatus.DEAD, AccountStatus.DISCONNECTED]))
        )
    )
    today = now.date()
    week_ago = dict(
        (
            await db.execute(
                select(AccountHealthDay.account_id, AccountHealthDay.rating).where(
                    AccountHealthDay.day == today - timedelta(days=7)
                )
            )
        ).all()
    )
    raw_all = await features_of(db, accounts, now)
    offsets = await own_offsets(db, [a.id for a in accounts], now)
    dead = list(await db.scalars(select(TgAccount).where(TgAccount.status == AccountStatus.DEAD)))
    own_levels, ceilings = await pace_for(db, accounts, [*accounts, *dead], now)
    for account in accounts:
        raw = raw_all[account.id]
        x = transform(raw)
        offset = offsets.get(account.id, 0.0)
        risk = 1 / (1 + math.exp(-(model.logit(x) + offset)))
        rating = rating_of(risk)
        why = reasons(model, x)
        own = rating - rating_of(model.risk(x))
        if own:  # its own history: an account that took more (or fewer) blocks than accounts like it
            why = sorted([*why, {"factor": "own_history", "points": own}], key=lambda r: int(r["points"]))
        await db.execute(
            insert(AccountHealthDay)
            .values(
                account_id=account.id,
                day=today,
                features=raw,
                risk=risk,
                rating=rating,
                model_version=model.version,
                reasons=why,
            )  # fmt: skip
            .on_conflict_do_update(
                index_elements=["account_id", "day"],
                set_={"features": raw, "risk": risk, "rating": rating, "model_version": model.version, "reasons": why},
            )
        )
        account.health_rating, account.health_reasons, account.health_at = rating, why, now
        account.health_pace = safe_pace(own_levels[account.id], ceilings, risk)
        account.health_advice = advice(raw, rating, account.health_pace)
        account.health_trend = rating - week_ago[account.id] if account.id in week_ago else None
    await db.execute(
        update(TgAccount)
        .where(TgAccount.status == AccountStatus.DEAD, TgAccount.health_rating.is_distinct_from(0))
        .values(health_rating=0, health_trend=None, health_reasons=[{"factor": "dead", "points": -100}], health_at=now)
    )
    return len(accounts)


async def label_snapshots(db: AsyncSession, now: datetime | None = None) -> int:
    """Give the snapshots whose week has passed their label: a serious incident in the 7 days after the day, or none.
    Caller commits. Returns how many were labelled."""
    now = now or datetime.now(UTC)
    last_day: date = (now - HORIZON).date() - timedelta(days=1)  # its whole following week is over
    rows = list(
        await db.scalars(
            select(AccountHealthDay).where(AccountHealthDay.label.is_(None), AccountHealthDay.day <= last_day)
        )
    )
    if not rows:
        return 0
    ids = sorted({r.account_id for r in rows})
    start = datetime.combine(min(r.day for r in rows), time(), UTC)
    incidents = await _incident_times(db, ids, start, now)
    for row in rows:
        begin = datetime.combine(row.day + timedelta(days=1), time(), UTC)
        end = begin + HORIZON
        row.label = any(begin <= i.at < end for i in incidents.get(row.account_id, []))
        row.labeled_at = now
    return len(rows)


INCIDENTS_NEEDED = 30  # labelled incidents (all accounts) before the first learned model (ADR-063, stage 2)


def zone_of(rating: int | None) -> str | None:
    if rating is None:
        return None
    return "healthy" if rating >= 70 else "risk" if rating >= 40 else "critical"


async def model_state(db: AsyncSession) -> dict[str, object]:
    model = await active_model(db)
    positives = await db.scalar(select(func.count()).where(AccountHealthDay.label.is_(True))) or 0
    labelled = await db.scalar(select(func.count()).where(AccountHealthDay.label.is_not(None))) or 0
    return {
        "version": model.version,
        "learned": model.learned,
        "incidents_learned": positives,
        "incidents_needed": INCIDENTS_NEEDED,
        "snapshots_labelled": labelled,
    }


async def account_health(db: AsyncSession, account: TgAccount, now: datetime | None = None) -> dict[str, object]:
    """What the panel shows for one account: the rating, the reasons and the last 30 days."""
    now = now or datetime.now(UTC)
    rows = list(
        await db.scalars(
            select(AccountHealthDay)
            .where(AccountHealthDay.account_id == account.id, AccountHealthDay.day >= now.date() - timedelta(days=30))
            .order_by(AccountHealthDay.day)
        )
    )
    latest = rows[-1] if rows else None
    dead = account.status == AccountStatus.DEAD
    return {
        "rating": account.health_rating,
        "trend": account.health_trend,
        "risk": 1.0 if dead else latest.risk if latest else None,
        "zone": zone_of(account.health_rating),
        "reasons": account.health_reasons or [],
        "history": [{"day": r.day, "rating": r.rating} for r in rows],
        "updated_at": account.health_at,
        "pace": account.health_pace or {},
        "advice": [] if dead else account.health_advice or [],
        "model": await model_state(db),
    }
