"""Daily snapshots of the accounts for the health rating, and their labels 7 days later (ADR-063).

A snapshot is the numbers of an account on a UTC day (the latest computation of the day is kept) with the risk the
model gave it. Seven days on, it gets its label: did a serious incident come in the week after. Those labelled days are
what the model learns from (stage 2). Every number comes from what the service stores already (ADR-050)."""

import math
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import Integer, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountEvent, AccountHealthDay, Publication, TgAccount
from app.models.enums import AccountEventType, AccountStatus, PublicationStatus, SpamStatus
from app.services.analytics.limits import (
    SEND_KINDS,
    age_group,
    build_limits,
    incidents_from_events,
    load_timelines,
    risk_lines,
)
from app.services.analytics.period import Period
from app.services.health.model import Model, rating_of, reasons, transform
from app.services.health.pace import PACE_ACTIONS, DayFacts, adjust, advice, cap_of, pace_for, safe_pace, with_fallback
from app.services.health.training import active_model
from app.services.settings import account_limits, get_setting, set_setting
from app.services.telegram.freeze import FROZEN

LIMIT_LINES = "limit_lines"  # `ServiceSetting` key: the service's line before a block, worked out with the snapshots

SERIOUS = {"peer_flood", "spam_limited", "spam_blocked", "dead", "frozen"}  # not a short FloodWait (ADR-063, 065)
PEER_FLOOD_CODES = {"PEER_FLOOD", "ACCOUNT_RESTRICTED"}
# The state right now outweighs any history (owner, 2026-11-22: "a blocked account showed green"): (risk at least,
# reason). A block can be told by @SpamBot or by Telegram's answer before the next snapshot (3 hours) comes.
BLOCKED_RISK, LIMITED_RISK, PEER_FLOOD_RISK = 0.95, 0.75, 0.70
FROZEN_RISK = 0.97  # frozen by Telegram (ADR-065): read-only, deleted unless an appeal wins


def state_floor(account: TgAccount, now: datetime) -> tuple[float, str] | None:
    """(the least risk, its reason) the account's current state means, or None when nothing is wrong now."""
    if account.status == AccountStatus.DEAD:
        return 1.0, "dead"
    if account.last_error == FROZEN and account.status != AccountStatus.DISCONNECTED:
        return FROZEN_RISK, "frozen_now"
    if account.spam_status == SpamStatus.BLOCKED:
        return BLOCKED_RISK, "blocked_now"
    if account.spam_status == SpamStatus.LIMITED and (account.spam_until is None or _utc(account.spam_until) > now):
        return LIMITED_RISK, "limited_now"
    if account.status == AccountStatus.PAUSED and account.last_error in PEER_FLOOD_CODES:
        if account.paused_until is None or _utc(account.paused_until) > now:
            return PEER_FLOOD_RISK, "peer_flood_now"
    return None


def effective(
    account: TgAccount, now: datetime | None = None
) -> tuple[int | None, list[dict[str, Any]], list[dict[str, Any]]]:
    """(rating, reasons, advice) to show now: the stored ones, lowered at once when the current state is bad (a block
    found after the last snapshot), none for a switched-off account."""
    now = now or datetime.now(UTC)
    if account.status == AccountStatus.DISCONNECTED:
        return None, [], []
    rating, reasons, advice_list = (
        account.health_rating,
        list(account.health_reasons or []),
        list(account.health_advice or []),
    )
    floor = state_floor(account, now)
    if floor is None:
        return rating, reasons, advice_list
    risk, code = floor
    capped = rating_of(risk)
    if rating is None or rating > capped:
        lost = capped - (rating if rating is not None else 100)
        reasons = [{"factor": code, "points": lost}, *(r for r in reasons if r.get("factor") != code)]
        rating = capped
    hint: dict[str, Any] = {"code": "blocked"} if code in ("blocked_now", "dead") else {"code": "rest"}
    if code == "limited_now" and account.spam_until:
        hint = {"code": "limited_until", "until": _utc(account.spam_until).isoformat()}
    if code == "frozen_now":  # when it is deleted unless appealed, and where to appeal
        hint = {"code": "frozen", "until": _utc(account.frozen_until).isoformat() if account.frozen_until else None,
                "appeal_url": account.freeze_appeal_url}  # fmt: skip
    if not advice_list or advice_list[0].get("code") != hint["code"]:
        advice_list = [hint, *(a for a in advice_list if a.get("code") not in ("ok", "risk_zone", hint["code"]))]
    return rating, reasons, advice_list


HORIZON = timedelta(days=7)  # the label looks this far ahead
LABEL_AFTER = HORIZON + timedelta(days=1)  # a snapshot of day D gets its label on D + 8 (its whole week is over)
HISTORY = timedelta(days=90)
SENDS = ("message", "comment", "direct")
INCIDENT_EVENTS = [
    AccountEventType.FLOOD_WAIT,
    AccountEventType.SPAM_CHECK,
    AccountEventType.STATUS_CHANGED,
    AccountEventType.FROZEN,
]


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
            "messages_1d": day["message"],
            "comments_1d": day["comment"],
            "direct_1d": day["direct"],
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


LOAD_ACTIONS = {"message": "messages_1d", "comment": "comments_1d", "direct": "direct_1d", "join": "joins_1d"}


def load_ratios(
    raw: dict[str, float], pace: dict[str, int | None], ceilings: dict[str, float | None]
) -> dict[str, float]:
    """How hard the account works compared with (a) its own safe amount and (b) what the service's accounts did in
    the 24 hours before a block — the largest of its actions (owner, 2026-11-22: green, then blocked). 1.0 = as much."""
    over_safe = max((raw.get(k, 0) / v for a, k in LOAD_ACTIONS.items() if (v := pace.get(a))), default=0.0)
    near_block = max((raw.get(k, 0) / v for a, k in LOAD_ACTIONS.items() if (v := ceilings.get(a))), default=0.0)
    return {"load_vs_safe": round(over_safe, 3), "load_vs_blocks": round(near_block, 3)}


def learn_pace(
    account: TgAccount,
    own: dict[str, float | None],
    ceilings: dict[str, float | None],
    facts: DayFacts,
    risk: float,
    rating: int,
    defaults: dict[str, int],
    today: date,
) -> None:
    """Once a UTC day, move each action's safe amount by what yesterday showed (owner, 2026-11-21): the start comes
    from what is known (own calm level / the service's ceiling, else the account's daily limit lowered by the risk),
    then up after a calm day near it, down after trouble — see `pace.adjust`."""
    state = dict(account.health_pace_state or {})
    if state.get("day") == today.isoformat() and state.get("values"):
        return  # today's step is made: later snapshots of the day keep it
    start, _ = with_fallback(safe_pace(own, ceilings, risk), account, risk, defaults)
    values: dict[str, float | None] = dict(state.get("values") or {})
    moves = {}
    for action in PACE_ACTIONS:
        before = values.get(action)
        value, code = adjust(
            before, start.get(action), facts.used[action], facts, rating, cap_of(action, account, defaults)
        )
        values[action] = value
        moves[action] = {"code": code, "from": int(before) if before is not None else None,
                         "to": int(value) if value is not None else None, "used": facts.used[action]}  # fmt: skip
    account.health_pace_state = {"day": today.isoformat(), "values": values, "moves": moves}
    account.health_pace = {a: int(v) if v is not None else None for a, v in values.items()}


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
    data = await pace_for(db, accounts, [*accounts, *dead], now)
    own_levels, ceilings, yesterday = data.own, data.ceilings, data.yesterday
    defaults = await account_limits(db)
    for account in accounts:
        raw = raw_all[account.id]
        raw.update(load_ratios(raw, account.health_pace or {}, ceilings))
        x = transform(raw)
        offset = offsets.get(account.id, 0.0)
        risk = 1 / (1 + math.exp(-(model.logit(x) + offset)))
        floor = state_floor(account, now)
        if floor is not None:  # blocked / limited right now: whatever the history says
            risk = max(risk, floor[0])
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
        learn_pace(account, own_levels[account.id], ceilings, yesterday[account.id], risk, rating, defaults, today)
        account.health_advice = advice(raw, rating, account.health_pace or {}, why)
        account.health_rating, account.health_reasons, account.health_advice = effective(account, now)
        account.health_trend = rating - week_ago[account.id] if account.id in week_ago else None
    await db.execute(
        update(TgAccount)
        .where(TgAccount.status == AccountStatus.DEAD, TgAccount.health_rating.is_distinct_from(0))
        .values(health_rating=0, health_trend=None, health_reasons=[{"factor": "dead", "points": -100}], health_at=now)
    )
    await save_service_lines(db, [*accounts, *dead], data, now)
    return len(accounts)


async def save_service_lines(db: AsyncSession, accounts: list[TgAccount], data: Any, now: datetime) -> None:
    """The line before a block over every account of the service (ADR-064), from the data the snapshot read: only
    numbers. Kept as a service setting; the admin area and the account cards read it."""
    period = data.period
    out = build_limits(accounts, data.timelines, data.incidents, period)
    out.lines = risk_lines(accounts, data.timelines, data.incidents, period.start, now)
    value = out.model_dump(mode="json")
    value["computed_at"] = now.isoformat()
    await set_setting(db, LIMIT_LINES, value, None)


async def service_lines(db: AsyncSession) -> dict[str, Any] | None:
    return await get_setting(db, LIMIT_LINES)


def line_for_age(stored: dict[str, Any] | None, days: int) -> dict[str, Any]:
    """The service's line for all sends of accounts this old, per window: {window: {status, line, age}}."""
    age = age_group(days)
    out: dict[str, Any] = {}
    for line in (stored or {}).get("lines", []):
        if line["kind"] == "all" and line["age"] == age and line.get("incident", "all") == "all":
            out[line["window"]] = {"status": line["status"], "line": line["line"], "age": age}
    return out


async def label_snapshots(db: AsyncSession, now: datetime | None = None) -> int:
    """Give the snapshots whose week has passed their label: a serious incident in the 7 days after the day, or none.
    Caller commits. Returns how many were labelled."""
    now = now or datetime.now(UTC)
    last_day: date = now.date() - LABEL_AFTER  # its whole following week is over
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


def labelling_dates(
    labelled: int, pending: list[tuple[date, int]], needed: int, today: date
) -> tuple[date | None, date | None]:
    """When the oldest waiting snapshot gets its label, and roughly when `needed` labelled snapshots are reached
    (the waiting ones by their days, then as many a day as the latest day had: one per living account). `pending` is
    (day, snapshots without a label), oldest first. None: nothing waits / already reached / no snapshots a day."""
    first = max(pending[0][0] + LABEL_AFTER, today) if pending else None
    if labelled >= needed:
        return first, None
    total = labelled
    for day, n in pending:
        total += n
        if total >= needed:
            return first, max(day + LABEL_AFTER, today)
    per_day = pending[-1][1] if pending else 0
    if per_day <= 0:
        return first, None
    start = max(pending[-1][0] + timedelta(days=1), today)
    last = start + timedelta(days=math.ceil((needed - total) / per_day) - 1)
    return first, last + LABEL_AFTER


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
    # What it has done in the last 24 hours, counted now (the snapshot can be 3 hours old): next to the safe pace.
    timelines, _ = await load_timelines(db, [account], Period(now - timedelta(days=1), now, "UTC", "day"))
    line = timelines[account.id]
    done = line.amounts(now, timedelta(days=1))
    # The counter of sends (ADR-064): the last hour, day and week, next to the service's line for accounts this old.
    sent = {}
    for window, span in (("1h", timedelta(hours=1)), ("24h", timedelta(days=1)), ("7d", timedelta(days=7))):
        amounts = line.amounts(now, span)
        sent[window] = {**{k: amounts[k] for k in SEND_KINDS}, "all": sum(amounts[k] for k in SEND_KINDS)}
    age_days = max((now - _utc(account.created_at)).days, 0)
    pace = {} if dead else account.health_pace or {}
    shown, reasons, advice_now = effective(account, now)
    floor = state_floor(account, now)
    moves = {} if dead else (account.health_pace_state or {}).get("moves", {})
    return {
        "rating": shown,
        "trend": account.health_trend if shown is not None else None,
        "risk": 1.0
        if dead
        else max(latest.risk if latest else 0.0, floor[0] if floor else 0.0)
        if latest or floor
        else None,
        "zone": zone_of(shown),
        "reasons": reasons,
        "history": [{"day": r.day, "rating": r.rating} for r in rows],
        "updated_at": account.health_at,
        "pace": pace,
        "pace_moves": moves,
        "today": {a: done[a] for a in ("message", "comment", "direct", "join")},
        "sent": sent,
        "line": line_for_age(await service_lines(db), age_days),
        "advice": [] if dead else advice_now,
        "model": await model_state(db),
    }
