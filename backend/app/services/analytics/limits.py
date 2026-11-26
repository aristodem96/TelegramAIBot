"""What an account did before Telegram limited it (ADR-050, docs/modules/analytics.md).

Two views over the same data:
- one account: how many actions of each kind it made per hour / day, the incidents (FloodWait, PeerFlood, @SpamBot
  "limited" / "blocked", a dead session) and what was done in the hour, six hours and day before each of them;
- all the accounts together: the typical amounts before an incident of each kind, and how a day with trouble differs
  from a day without it. This is how the real limits show themselves.

Actions are counted from what is stored already: sends (`Publication`: groups and channel comments), private messages
(`CampaignRecipient`), joins (`JoinItem`), leaves (`AccountEvent` CHAT_LEFT), account interaction messages
(`InteractionMessage`), auto-replies (`AutoReply`, kind `reply`) and the service owner's task sends (`OwnerTaskItem`:
a post, a comment or a private message by its target). Nothing new is recorded: only reading.

ADR-064 adds the line before a block (`risk_lines`): for every hour of every account, how much it had sent in the hour
and the day before, and whether a serious incident came within the next 24 hours; grouped by the load, the share of
such hours tells where the risk jumps.
"""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from statistics import quantiles

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AccountEvent,
    AutoReply,
    CampaignRecipient,
    Chat,
    InteractionMessage,
    JoinItem,
    OwnerTask,
    OwnerTaskItem,
    Publication,
    TgAccount,
)
from app.models.enums import (
    AccountEventType,
    AutoReplyStatus,
    ChatType,
    JoinItemStatus,
    OwnerItemStatus,
    OwnerTargetKind,
    PublicationStatus,
    RecipientStatus,
)
from app.schemas.analytics import (
    AccountActivityOut,
    ActionAmounts,
    ActivityMarker,
    ActivityPoint,
    DayCompare,
    DayStats,
    IncidentOut,
    LimitsOut,
    RiskBucket,
    RiskLine,
    Spread,
    TypicalBefore,
)
from app.services.analytics.period import Period, bucket_key, bucket_keys
from app.services.analytics.stats import period_out

# The order is the chart's order and colors; `reply` (auto-replies, ADR-064) came last.
ACTIONS = ("message", "comment", "direct", "join", "leave", "dialog", "reply")
INCIDENTS = ("flood_wait", "peer_flood", "spam_limited", "spam_blocked", "dead", "frozen")
LOOKBACK = timedelta(days=7)  # the week before the period is read too: an incident at its start has a past
MERGE = timedelta(minutes=30)  # the same kind of incident again within this time is the same incident (a repeat)
RUN_GAP = timedelta(minutes=30)  # a pause this long ends a "run" of continuous work
PEER_FLOOD_CODES = {"PEER_FLOOD", "ACCOUNT_RESTRICTED"}
INCIDENTS_LIMIT = 200
GROUP_ACTIONS = ("message", "comment", "direct", "reply")  # the sends Telegram counts against spam limits
SEND_KINDS = ("message", "comment", "direct", "reply")  # what the line before a block is looked for (and all of them)


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


@dataclass
class Incident:
    at: datetime
    kind: str
    during: str | None = None
    code: str | None = None
    seconds: int | None = None
    repeats: int = 0


@dataclass
class Timeline:
    """One account's moments of action, by kind, each list sorted."""

    moments: dict[str, list[datetime]] = field(default_factory=lambda: {a: [] for a in ACTIONS})

    def add(self, action: str, at: datetime) -> None:
        self.moments[action].append(_utc(at))

    def sort(self) -> None:
        for values in self.moments.values():
            values.sort()

    def count(self, action: str, start: datetime, end: datetime) -> int:
        """Moments in [start, end)."""
        values = self.moments[action]
        return bisect_left(values, end) - bisect_left(values, start)

    def amounts(self, end: datetime, window: timedelta) -> dict[str, int]:
        return {a: self.count(a, end - window, end) for a in ACTIONS}

    def peak(self, end: datetime, window: timedelta, span: timedelta = timedelta(hours=1)) -> int:
        """The most sends (GROUP_ACTIONS) in any `span` within [end - window, end)."""
        start = end - window
        moments = sorted(
            at
            for action in GROUP_ACTIONS
            for at in self.moments[action][
                bisect_left(self.moments[action], start) : bisect_left(self.moments[action], end)
            ]
        )
        best = first = 0
        for last, at in enumerate(moments):
            while at - moments[first] >= span:
                first += 1
            best = max(best, last - first + 1)
        return best

    def run(self, end: datetime) -> tuple[int, int]:
        """(actions, minutes) of the run that ended at `end`: all the actions since a pause of `RUN_GAP` or more."""
        merged = sorted(
            at
            for action in (*GROUP_ACTIONS, "join", "dialog")
            for at in self.moments[action][: bisect_left(self.moments[action], end)]
        )
        if not merged:
            return 0, 0
        start_index = len(merged) - 1
        while start_index > 0 and merged[start_index] - merged[start_index - 1] < RUN_GAP:
            start_index -= 1
        run = merged[start_index:]
        return len(run), int((end - run[0]).total_seconds() // 60) if end > run[0] else 0


def incident_kind_of_flood(code: str | None) -> str:
    return "peer_flood" if code in PEER_FLOOD_CODES else "flood_wait"


def _parse_time(value: object) -> datetime | None:
    try:
        return _utc(datetime.fromisoformat(str(value))) if value else None
    except ValueError:
        return None


def incidents_from_events(events: list[AccountEvent]) -> list[Incident]:
    """Events -> incidents, oldest first; the same kind again within `MERGE` is counted as a repeat of the first."""
    found: list[Incident] = []
    for event in sorted(events, key=lambda e: (_utc(e.created_at), e.id or 0)):
        data = event.data or {}
        at = _utc(event.created_at)
        if event.type == AccountEventType.FLOOD_WAIT:
            incident = Incident(at, incident_kind_of_flood(data.get("code")), data.get("during"), data.get("code"),
                                int(data["seconds"]) if data.get("seconds") is not None else None)  # fmt: skip
        elif event.type == AccountEventType.SPAM_CHECK and data.get("status") in ("limited", "blocked"):
            incident = Incident(at, f"spam_{data['status']}", data.get("trigger"))
        elif event.type == AccountEventType.STATUS_CHANGED and data.get("new") == "dead":
            incident = Incident(at, "dead", None, data.get("reason"))
        elif event.type == AccountEventType.FROZEN:
            # ADR-065: the moment Telegram froze it (from its app config), not when the service noticed
            since = _parse_time(data.get("since"))
            incident = Incident(since if since and since <= at else at, "frozen", data.get("during"), data.get("code"))
        else:
            continue
        same = next((i for i in reversed(found) if i.kind == incident.kind), None)
        if same is not None and incident.at - same.at <= MERGE:
            same.repeats += 1
            continue
        found.append(incident)
    return found


async def load_timelines(
    db: AsyncSession, accounts: list[TgAccount], period: Period
) -> tuple[dict[int, Timeline], dict[int, list[Incident]]]:
    """Timelines and incidents of the accounts. Reads from a day before the period so the first incident has a past."""
    ids = [a.id for a in accounts]
    timelines = {i: Timeline() for i in ids}
    incidents: dict[int, list[Incident]] = {i: [] for i in ids}
    if not ids:
        return timelines, incidents
    start, end = period.start - LOOKBACK, period.end

    rows = await db.execute(
        select(Publication.account_id, Chat.type, Publication.sent_at, Publication.scheduled_at)
        .join(Chat, Chat.id == Publication.chat_id)
        .where(
            Publication.account_id.in_(ids),
            Publication.status == PublicationStatus.SENT,
            Publication.scheduled_at >= start - timedelta(days=1),
            Publication.scheduled_at < end + timedelta(days=1),
        )
    )
    for account_id, chat_type, sent_at, scheduled_at in rows:
        at = sent_at or scheduled_at
        if start <= at < end:
            timelines[account_id].add("comment" if chat_type == ChatType.CHANNEL else "message", at)
    for account_id, at in await db.execute(
        select(CampaignRecipient.account_id, CampaignRecipient.sent_at).where(
            CampaignRecipient.account_id.in_(ids),
            CampaignRecipient.status == RecipientStatus.SENT,
            CampaignRecipient.sent_at >= start,
            CampaignRecipient.sent_at < end,
        )
    ):
        timelines[account_id].add("direct", at)
    for account_id, at in await db.execute(
        select(JoinItem.account_id, JoinItem.done_at).where(
            JoinItem.account_id.in_(ids),
            JoinItem.status.in_([JoinItemStatus.JOINED, JoinItemStatus.REQUESTED]),
            JoinItem.done_at >= start,
            JoinItem.done_at < end,
        )
    ):
        timelines[account_id].add("join", at)
    for account_id, at in await db.execute(
        select(InteractionMessage.sender_account_id, InteractionMessage.created_at).where(
            InteractionMessage.sender_account_id.in_(ids),
            InteractionMessage.created_at >= start,
            InteractionMessage.created_at < end,
        )
    ):
        timelines[account_id].add("dialog", at)
    for account_id, at in await db.execute(
        select(AutoReply.account_id, AutoReply.created_at).where(
            AutoReply.account_id.in_(ids),
            AutoReply.status == AutoReplyStatus.SENT,
            AutoReply.created_at >= start,
            AutoReply.created_at < end,
        )
    ):
        timelines[account_id].add("reply", at)
    owner_kind = {OwnerTargetKind.CHAT: "message", OwnerTargetKind.COMMENTS: "comment", OwnerTargetKind.USER: "direct"}
    for account_id, target, at in await db.execute(
        select(OwnerTaskItem.account_id, OwnerTask.target_kind, OwnerTaskItem.sent_at)
        .join(OwnerTask, OwnerTask.id == OwnerTaskItem.task_id)
        .where(
            OwnerTaskItem.account_id.in_(ids),
            OwnerTaskItem.status == OwnerItemStatus.SENT,
            OwnerTaskItem.sent_at >= start,
            OwnerTaskItem.sent_at < end,
        )
    ):
        timelines[account_id].add(owner_kind.get(target, "message"), at)
    events = list(
        await db.scalars(
            select(AccountEvent).where(
                AccountEvent.account_id.in_(ids),
                AccountEvent.type.in_(
                    [
                        AccountEventType.FLOOD_WAIT,
                        AccountEventType.SPAM_CHECK,
                        AccountEventType.STATUS_CHANGED,
                        AccountEventType.FROZEN,
                        AccountEventType.CHAT_LEFT,
                    ]  # fmt: skip
                ),
                AccountEvent.created_at >= start - timedelta(days=30),  # a month back: "time since the previous one"
                AccountEvent.created_at < end,
            )
        )
    )
    by_account: dict[int, list[AccountEvent]] = defaultdict(list)
    for event in events:
        if event.type == AccountEventType.CHAT_LEFT:
            if start <= _utc(event.created_at):
                timelines[event.account_id].add("leave", event.created_at)
        else:
            by_account[event.account_id].append(event)
    for account_id, items in by_account.items():
        incidents[account_id] = incidents_from_events(items)
    for timeline in timelines.values():
        timeline.sort()
    return timelines, incidents


def describe_incident(
    incident: Incident, timeline: Timeline, previous: Incident | None, account: TgAccount
) -> IncidentOut:
    run_actions, run_minutes = timeline.run(incident.at)
    return IncidentOut(
        at=incident.at,
        kind=incident.kind,
        during=incident.during,
        code=incident.code,
        seconds=incident.seconds,
        repeats=incident.repeats,
        before_10m=ActionAmounts(**timeline.amounts(incident.at, timedelta(minutes=10))),
        before_1h=ActionAmounts(**timeline.amounts(incident.at, timedelta(hours=1))),
        before_6h=ActionAmounts(**timeline.amounts(incident.at, timedelta(hours=6))),
        before_24h=ActionAmounts(**timeline.amounts(incident.at, timedelta(hours=24))),
        before_7d=ActionAmounts(**timeline.amounts(incident.at, timedelta(days=7))),
        peak_1h=timeline.peak(incident.at, timedelta(hours=24)),
        run_actions=run_actions,
        run_minutes=run_minutes,
        hours_since_previous=round((incident.at - previous.at).total_seconds() / 3600, 1) if previous else None,
        account_age_days=max((incident.at - _utc(account.created_at)).days, 0),
    )


def _series(timeline: Timeline, period: Period) -> list[ActivityPoint]:
    counts: dict[str, dict[str, int]] = {key: dict.fromkeys(ACTIONS, 0) for key in bucket_keys(period)}
    for action, values in timeline.moments.items():
        for at in values:
            if period.start <= at < period.end:
                key = bucket_key(at.astimezone(period.tz), period.bucket)
                if key in counts:
                    counts[key][action] += 1
    return [ActivityPoint(t=key, **row) for key, row in counts.items()]


def account_activity(
    account: TgAccount, timeline: Timeline, incidents: list[Incident], period: Period
) -> AccountActivityOut:
    described = []
    for index, incident in enumerate(incidents):
        if not (period.start <= incident.at < period.end):
            continue
        described.append(describe_incident(incident, timeline, incidents[index - 1] if index else None, account))
    described.reverse()  # newest first
    markers = [
        (bucket_key(i.at.astimezone(period.tz), period.bucket), i.kind) for i in incidents
        if period.start <= i.at < period.end
    ]  # fmt: skip
    return AccountActivityOut(
        period=period_out(period),
        series=_series(timeline, period),
        incidents=described[:INCIDENTS_LIMIT],
        markers=[ActivityMarker(t=t, kind=k) for t, k in markers],
        totals=ActionAmounts(**{a: timeline.count(a, period.start, period.end) for a in ACTIONS}),
    )


# ---- all accounts ----


def spread(values: list[int]) -> Spread | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) >= 4:
        q1, q2, q3 = quantiles(ordered, n=4, method="inclusive")
    else:
        q1, q2, q3 = ordered[0], ordered[len(ordered) // 2], ordered[-1]
    return Spread(min=ordered[0], p25=round(q1), median=round(q2), p75=round(q3), max=ordered[-1])


def _local_day(at: datetime, period: Period) -> str:
    return at.astimezone(period.tz).strftime("%Y-%m-%d")


def build_limits(
    accounts: list[TgAccount], timelines: dict[int, Timeline], incidents: dict[int, list[Incident]], period: Period
) -> LimitsOut:
    before: dict[str, list[dict[str, int]]] = defaultdict(list)
    accounts_by_kind: dict[str, set[int]] = defaultdict(set)
    trouble_days: dict[int, set[str]] = defaultdict(set)
    for account in accounts:
        timeline = timelines[account.id]
        for incident in incidents[account.id]:
            if not (period.start <= incident.at < period.end):
                continue
            before[incident.kind].append(timeline.amounts(incident.at, timedelta(hours=24)))
            accounts_by_kind[incident.kind].add(account.id)
            trouble_days[account.id].add(_local_day(incident.at, period))
    kinds = []
    for kind in INCIDENTS:
        rows = before.get(kind)
        if not rows:
            continue
        kinds.append(
            TypicalBefore(
                kind=kind,
                incidents=len(rows),
                accounts=len(accounts_by_kind[kind]),
                before_24h={a: spread([r[a] for r in rows]) for a in ACTIONS if any(r[a] for r in rows)},
            )
        )

    ok_values: dict[str, list[int]] = defaultdict(list)
    bad_values: dict[str, list[int]] = defaultdict(list)
    for account in accounts:
        timeline = timelines[account.id]
        days: dict[str, dict[str, int]] = {}
        for action, values in timeline.moments.items():
            for at in values:
                if period.start <= at < period.end:
                    days.setdefault(_local_day(at, period), dict.fromkeys(ACTIONS, 0))[action] += 1
        for day, row in days.items():
            target = bad_values if day in trouble_days[account.id] else ok_values
            for action in (*GROUP_ACTIONS, "join", "leave", "dialog"):
                if row[action]:
                    target[action].append(row[action])
    compare = [
        DayCompare(
            action=action,
            ok=DayStats(days=len(ok_values[action]), spread=spread(ok_values[action])),
            trouble=DayStats(days=len(bad_values[action]), spread=spread(bad_values[action])),
        )
        for action in (*GROUP_ACTIONS, "join", "leave", "dialog")
        if ok_values[action] or bad_values[action]
    ]
    return LimitsOut(
        period=period_out(period),
        accounts=len(accounts),
        incidents=sum(len(v) for v in before.values()),
        kinds=kinds,
        days=compare,
    )


# ---- the line before a block (ADR-064) ----

SERIOUS_KINDS = ("peer_flood", "spam_limited", "spam_blocked", "dead", "frozen")  # a short FloodWait is not a block
# What counts as "a block" for the line (ADR-065): every serious incident, or only a freeze by Telegram.
LINE_INCIDENTS = {"all": SERIOUS_KINDS, "frozen": ("frozen",)}
LINE_WINDOWS = {"1h": timedelta(hours=1), "24h": timedelta(hours=24)}
# The lower bound of each load group (sends in the window); the last group is open.
LINE_EDGES = {
    "1h": (0, 1, 3, 5, 7, 11, 16, 21, 31),
    "24h": (0, 1, 6, 11, 16, 21, 31, 41, 51, 76, 101, 151, 201),
}
AGE_GROUPS = (("0-7", 0, 7), ("7-30", 7, 30), ("30-90", 30, 90), ("90+", 90, None))  # days in the service
LINE_STEP = timedelta(hours=1)  # one look per account and hour
LINE_AHEAD = timedelta(hours=24)  # an incident this soon after the hour counts against its load
LINE_REST = timedelta(hours=48)  # hours right after a serious incident say nothing about the load (the account rests)
LINE_MIN_WINDOWS = 48  # account-hours in a load group before its share is trusted (two account-days)
LINE_MIN_INCIDENTS = 5  # fewer incidents in a slice: "too little data", no line
LINE_JUMP, LINE_MARGIN = 2.0, 0.02  # the risk "jumps" above max(2 x base, base + 2 points)


def age_group(days: int) -> str:
    return next(name for name, low, high in AGE_GROUPS if days >= low and (high is None or days < high))


@dataclass
class _Slice:
    windows: list[int]
    positives: list[int]
    incidents: list[set[tuple[int, datetime]]]
    accounts: set[int] = field(default_factory=set)

    @classmethod
    def new(cls, size: int) -> "_Slice":
        return cls([0] * size, [0] * size, [set() for _ in range(size)])


def _line_of(kind: str, window: str, age: str, incident: str, data: _Slice) -> RiskLine:
    edges = LINE_EDGES[window]
    buckets = [
        RiskBucket(
            low=low,
            high=edges[i + 1] - 1 if i + 1 < len(edges) else None,
            windows=data.windows[i],
            incidents=len(data.incidents[i]),
            risk=round(data.positives[i] / data.windows[i], 4) if data.windows[i] else 0.0,
            enough=data.windows[i] >= LINE_MIN_WINDOWS,
        )
        for i, low in enumerate(edges)
    ]
    total = len(set().union(*data.incidents))
    base_index = next((i for i, b in enumerate(buckets) if i and b.enough), None)
    out = RiskLine(kind=kind, window=window, age=age, incident=incident, status="few_data", line=None,  # type: ignore[arg-type]
                   base_risk=None, accounts=len(data.accounts), incidents=total, buckets=buckets)  # fmt: skip
    if base_index is None or total < LINE_MIN_INCIDENTS:
        return out
    base = buckets[base_index].risk
    limit = max(base * LINE_JUMP, base + LINE_MARGIN)
    tested = buckets[base_index]
    for bucket in buckets[base_index + 1 :]:
        if not bucket.enough:
            continue
        if bucket.risk > limit:
            return out.model_copy(update={"status": "found", "line": tested.high, "base_risk": base})
        tested = bucket
    return out.model_copy(
        update={
            "status": "not_reached",
            "line": tested.high if tested.high is not None else tested.low,
            "base_risk": base,
        }
    )


def risk_lines(
    accounts: list[TgAccount],
    timelines: dict[int, Timeline],
    incidents: dict[int, list[Incident]],
    start: datetime,
    end: datetime,
) -> list[RiskLine]:
    """The line before a block per kind of send, window, age group and what counts as a block (every serious incident
    or only a freeze), from the hours in [start, end - 24 h]."""
    slices: dict[tuple[str, str, str, str], _Slice] = {}
    for account in accounts:
        line = timelines.get(account.id)
        if line is None or not any(
            line.count(k, start - LINE_WINDOWS["24h"], end) for k in SEND_KINDS
        ):  # never sent: says nothing about the line
            continue
        serious = sorted(i.at for i in incidents.get(account.id, []) if i.kind in SERIOUS_KINDS)
        blocks = {mode: sorted(i.at for i in incidents.get(account.id, []) if i.kind in kinds_)
                  for mode, kinds_ in LINE_INCIDENTS.items()}  # fmt: skip
        dead_at = next((i.at for i in incidents.get(account.id, []) if i.kind == "dead"), None)
        created = _utc(account.created_at)
        first = max(start, created)
        t = first.replace(minute=0, second=0, microsecond=0)
        if t < first:
            t += LINE_STEP
        while t <= end - LINE_AHEAD and (dead_at is None or t < dead_at):
            i = bisect_right(serious, t)
            if i and t - serious[i - 1] < LINE_REST:
                t += LINE_STEP
                continue
            nexts = {}
            for mode, times in blocks.items():
                j = bisect_right(times, t)
                nexts[mode] = times[j] if j < len(times) and times[j] - t <= LINE_AHEAD else None
            ages = (age_group((t - created).days), "all")
            for window, span in LINE_WINDOWS.items():
                counts = {k: line.count(k, t - span, t) for k in SEND_KINDS}
                counts["all"] = sum(counts.values())
                edges = LINE_EDGES[window]
                for kind, n in counts.items():
                    b = bisect_right(edges, n) - 1
                    for age in ages:
                        for mode, nxt in nexts.items():
                            data = slices.get((kind, window, age, mode))
                            if data is None:
                                data = slices[(kind, window, age, mode)] = _Slice.new(len(edges))
                            data.windows[b] += 1
                            data.accounts.add(account.id)
                            if nxt is not None:
                                data.positives[b] += 1
                                data.incidents[b].add((account.id, nxt))
            t += LINE_STEP
    kinds = ("all", *SEND_KINDS)
    ages = ("all", *(name for name, _, _ in AGE_GROUPS))
    return [
        _line_of(kind, window, age, mode, slices[(kind, window, age, mode)])
        for mode in LINE_INCIDENTS
        for kind in kinds
        for window in LINE_WINDOWS
        for age in ages
        if (kind, window, age, mode) in slices
    ]
