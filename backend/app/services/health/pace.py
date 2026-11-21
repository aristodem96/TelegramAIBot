"""Safe pace and advice for an account (ADR-063, stage 3).

For each kind of action (posts in groups, comments, private messages, joins) the safe amount a day is the smaller of:
- the account's own calm level: the 75th percentile of its daily amount on the days of the last 30 that were not
  followed by a serious incident (at least 3 such days with that action);
- the service's ceiling: the lower quartile of what the accounts did in the 24 hours before a serious incident
  (at least 5 incidents with that action, ADR-050),
lowered by the account's risk. With no data for an action there is no number: the panel says so. Advice is a few plain
rules over the same numbers. Nothing is changed by itself (ADR-063): it is advice only."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, time, timedelta
from statistics import quantiles

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import TgAccount
from app.services.analytics.limits import Incident, Timeline, load_timelines
from app.services.analytics.period import Period

PACE_ACTIONS = ("message", "comment", "direct", "join")
SERIOUS = {"peer_flood", "spam_limited", "spam_blocked", "dead"}
WINDOW_DAYS = 30
MIN_OWN_DAYS = 3
MIN_INCIDENTS = 5
REST_HOURS = 48  # after a serious incident: rest this long


def _percentile(values: Sequence[int], q: int) -> float | None:
    """The q-th percentile (q in 1..99); a single value is its own percentile."""
    if not values:
        return None
    if len(values) == 1:
        return float(values[0])
    return quantiles(sorted(values), n=100, method="inclusive")[q - 1]


def own_calm_levels(timeline: Timeline, incidents: Sequence[Incident], now: datetime) -> dict[str, float | None]:
    """Per action: the 75th percentile of the daily amount on calm days (no serious incident that day or the next)."""
    bad_days = {i.at.date() for i in incidents if i.kind in SERIOUS}
    bad_days |= {d - timedelta(days=1) for d in bad_days}
    today = now.date()
    out: dict[str, float | None] = {}
    for action in PACE_ACTIONS:
        amounts = []
        for back in range(1, WINDOW_DAYS + 1):
            day = today - timedelta(days=back)
            if day in bad_days:
                continue
            start = datetime.combine(day, time(), UTC)
            n = timeline.count(action, start, start + timedelta(days=1))
            if n:
                amounts.append(n)
        out[action] = _percentile(amounts, 75) if len(amounts) >= MIN_OWN_DAYS else None
    return out


def service_ceilings(
    timelines: Mapping[int, Timeline], incidents: Mapping[int, Sequence[Incident]]
) -> dict[str, float | None]:
    """Per action: the lower quartile of the amount in the 24 hours before a serious incident, all accounts."""
    before: dict[str, list[int]] = {a: [] for a in PACE_ACTIONS}
    for account_id, items in incidents.items():
        line = timelines.get(account_id)
        if line is None:
            continue
        for incident in items:
            if incident.kind not in SERIOUS:
                continue
            amounts = line.amounts(incident.at, timedelta(hours=24))
            for action in PACE_ACTIONS:
                if amounts[action]:
                    before[action].append(amounts[action])
    return {a: _percentile(v, 25) if len(v) >= MIN_INCIDENTS else None for a, v in before.items()}


def safe_pace(
    own: Mapping[str, float | None], ceiling: Mapping[str, float | None], risk: float
) -> dict[str, int | None]:
    out: dict[str, int | None] = {}
    for action in PACE_ACTIONS:
        known = [v for v in (own.get(action), ceiling.get(action)) if v is not None]
        out[action] = max(1, int(min(known) * (1 - risk))) if known else None
    return out


def advice(raw: Mapping[str, float], rating: int, pace: Mapping[str, int | None]) -> list[dict[str, object]]:
    """Plain advice from the numbers, the most urgent first: {code, ...params}."""
    out: list[dict[str, object]] = []
    since = float(raw.get("days_since_incident", -1))
    if 0 <= since * 24 < REST_HOURS:
        out.append({"code": "rest", "hours": int(REST_HOURS - since * 24)})
    elif rating < 40:
        out.append({"code": "slow_down"})
    joins_today, joins_safe = raw.get("joins_1d", 0), pace.get("join")
    if joins_safe is not None and joins_today >= joins_safe:
        out.append({"code": "no_more_joins", "done": int(joins_today), "safe": joins_safe})
    sends_today = raw.get("sends_1d", 0)
    sends_safe = sum(v for k, v in pace.items() if k != "join" and v is not None) or None
    if sends_safe is not None and sends_today > sends_safe:
        out.append({"code": "over_pace", "done": int(sends_today), "safe": sends_safe})
    if raw.get("days_in_service", 0) < 7 and not raw.get("dialogs_7d") and not raw.get("activity_7d"):
        out.append({"code": "warm_up"})
    sent, failed = raw.get("sent_7d", 0), raw.get("failed_7d", 0)
    if sent + failed >= 5 and failed / (sent + failed) > 0.3:
        out.append({"code": "check_failures", "percent": round(100 * failed / (sent + failed))})
    if not out:
        out.append({"code": "ok"})
    return out


async def pace_for(
    db: AsyncSession, accounts: Sequence[TgAccount], all_accounts: Sequence[TgAccount], now: datetime
) -> tuple[dict[int, dict[str, float | None]], dict[str, float | None]]:
    """(own calm levels per account, the service's ceilings). `all_accounts` include the dead ones: their incidents
    teach the ceilings too."""
    period = Period(now - timedelta(days=WINDOW_DAYS), now, "UTC", "day")
    timelines, incidents = await load_timelines(db, list(all_accounts), period)
    own = {a.id: own_calm_levels(timelines[a.id], incidents.get(a.id, []), now) for a in accounts}
    return own, service_ceilings(timelines, incidents)
