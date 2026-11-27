"""Scheduling of account interaction for many accounts at once (ADR-020, stage 4).

- The worker `tick` picks members whose `next_action_at` has come and queues one short `interaction_step` job each;
  no long sessions live in the worker, so the number of accounts is limited by the queue, not by processes.
- A step does ONE action of one account: reply in a dialog waiting for it, start a new dialog, react, or browse.
- Intensity gives the pace (intervals, reply delays, browsing time); daily / hourly limits apply on top of it.
- Working hours are in the group's time zone; a start is spread over a ramp-up so accounts do not act in a wave.
"""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified
from telethon import errors as tg_errors

from app.core.config import get_settings
from app.models import (
    AccountEvent,
    InteractionGroup,
    InteractionMember,
    InteractionMessage,
    InteractionPair,
    TgAccount,
)
from app.models.enums import (
    AccountEventType,
    AccountStatus,
    InteractionGroupStatus,
    InteractionIntensity,
    InteractionMemberStatus,
    InteractionPairStatus,
)
from app.services.events import account_event
from app.services.interaction import service
from app.services.settings import account_limits
from app.services.telegram import spam
from app.services.telegram.accounts import DEAD_SESSION_ERRORS

if TYPE_CHECKING:
    from app.services.telegram.activity import ActivityRunner
    from app.services.telegram.pool import ClientPool
    from app.services.telegram.reactions import ReactionLimiter

log = logging.getLogger(__name__)

LEASE = timedelta(minutes=10)  # a queued member is not queued again for this long (the step sets the real time)
STALE_DIALOG = timedelta(hours=12)  # an unanswered dialog is closed after this
RAMP_MAX = timedelta(minutes=30)  # start of a big group is spread over up to this
WINDOW_JITTER = timedelta(minutes=30)  # members wake up within this after the working hours begin


@dataclass(frozen=True)
class Pace:
    action_minutes: tuple[float, float]  # between two own actions of an account
    reply_minutes: tuple[float, float]  # the partner answers within this after a message
    browse_seconds: tuple[float, float]  # one browsing session
    browse_reaction_chance: int  # % of looked-at posts liked while browsing


PACES: dict[InteractionIntensity, Pace] = {
    InteractionIntensity.LOW: Pace((25, 70), (4, 25), (20, 45), 5),
    InteractionIntensity.MEDIUM: Pace((10, 30), (1.5, 10), (30, 60), 10),
    InteractionIntensity.HIGH: Pace((4, 12), (0.5, 4), (40, 80), 15),
}

# Action weights when nothing waits for a reply. A dialog waiting for the account is answered first.
START_WEIGHT, BROWSE_WEIGHT = 0.45, 0.55
START_BEFORE_REPLY_CHANCE = 0.3  # a dialog waits for an answer, the account still has dialogs to start today
REACT_ONLY_CHANCE = 0.08  # instead of replying right away, only react now (the reply comes on a later step)


def _now() -> datetime:
    return datetime.now(UTC)


def pace(group: InteractionGroup) -> Pace:
    return PACES[group.intensity]


def _uniform_minutes(rng: random.Random, bounds: tuple[float, float]) -> timedelta:
    return timedelta(minutes=rng.uniform(*bounds))


# ---- working hours ----


def _zone(group: InteractionGroup) -> ZoneInfo:
    try:
        return ZoneInfo(group.timezone or "UTC")
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def in_working_hours(group: InteractionGroup, now: datetime) -> bool:
    start, end = group.active_from_hour % 24, group.active_to_hour % 24
    if start == end:
        return True
    hour = now.astimezone(_zone(group)).hour
    return start <= hour < end if start < end else hour >= start or hour < end


def next_window_start(group: InteractionGroup, now: datetime) -> datetime:
    """The next moment the working hours begin (now, if they are on)."""
    if in_working_hours(group, now):
        return now
    local = now.astimezone(_zone(group))
    start = local.replace(hour=group.active_from_hour % 24, minute=0, second=0, microsecond=0)
    if start <= local:
        start += timedelta(days=1)
    return start.astimezone(UTC)


# ---- group lifecycle ----


async def start_group(
    db: AsyncSession, group: InteractionGroup, now: datetime | None = None, rng: random.Random | None = None
) -> None:
    """Activate the group; members start at random moments over a ramp-up (longer for bigger groups)."""
    now, rng = now or _now(), rng or random.Random()
    group.status = InteractionGroupStatus.ACTIVE
    group.started_at = group.started_at or now
    members = [m for m in group.members if m.status == InteractionMemberStatus.ACTIVE]
    ramp = min(RAMP_MAX, timedelta(seconds=30 * len(members)))
    begin = next_window_start(group, now)
    for member in members:
        member.next_action_at = begin + timedelta(seconds=rng.uniform(0, ramp.total_seconds()))


async def pause_group(db: AsyncSession, group: InteractionGroup) -> None:
    group.status = InteractionGroupStatus.PAUSED


async def stop_group(db: AsyncSession, group: InteractionGroup, now: datetime | None = None) -> int:
    """Stop the group and close its open dialogs. Returns the number of closed dialogs."""
    now = now or _now()
    group.status = InteractionGroupStatus.STOPPED
    pairs = list(
        await db.scalars(
            select(InteractionPair).where(
                InteractionPair.group_id == group.id, InteractionPair.status == InteractionPairStatus.ACTIVE
            )
        )
    )
    for pair in pairs:
        pair.status, pair.closed_at = InteractionPairStatus.CLOSED, now
    for member in group.members:
        member.next_action_at = None
    return len(pairs)


# ---- tick: who acts now ----


async def due_members(db: AsyncSession, now: datetime | None = None, limit: int | None = None) -> list[int]:
    """Members of active groups whose time has come. They are leased (next_action_at moves forward) so the next
    tick does not queue them again; out-of-hours members are moved to the next working window. Caller commits."""
    now = now or _now()
    limit = limit or get_settings().interaction_max_concurrency
    if not get_settings().interaction_enabled:
        return []
    rows = await db.execute(
        select(InteractionMember, InteractionGroup)
        .join(InteractionGroup, InteractionGroup.id == InteractionMember.group_id)
        .where(
            InteractionGroup.status == InteractionGroupStatus.ACTIVE,
            InteractionMember.status == InteractionMemberStatus.ACTIVE,
            or_(InteractionMember.next_action_at.is_(None), InteractionMember.next_action_at <= now),
        )
        .order_by(InteractionMember.next_action_at.nulls_first())
        .limit(limit * 3)
        .with_for_update(of=InteractionMember, skip_locked=True)
    )
    rng = random.Random()
    due: list[int] = []
    for member, group in rows:
        if group.ends_at and group.ends_at <= now:
            await stop_group(db, group, now)
            continue
        if not in_working_hours(group, now):
            member.next_action_at = next_window_start(group, now) + timedelta(
                seconds=rng.uniform(0, WINDOW_JITTER.total_seconds())
            )
            note_step(member, "idle", "OUT_OF_HOURS", now)
            continue
        if len(due) >= limit:
            break
        member.next_action_at = now + LEASE
        due.append(member.id)
    return due


async def member_accounts(db: AsyncSession, member_ids: list[int]) -> dict[int, int]:
    """member -> its account: a member's step runs in the worker process of its account (ADR-068)."""
    if not member_ids:
        return {}
    rows = await db.execute(
        select(InteractionMember.id, InteractionMember.account_id).where(InteractionMember.id.in_(member_ids))
    )
    return {member_id: account_id for member_id, account_id in rows.all()}


def note_step(member: InteractionMember, step: str, note: object = None, now: datetime | None = None) -> None:
    """Keep how the member's step ended, for the group page: a member that does not write says why."""
    member.last_step_at = now or _now()
    member.last_step = step
    member.last_step_note = str(note)[:200] if note not in (None, "") else None


def _who(account: TgAccount | None) -> str | None:
    if account is None:
        return None
    return f"@{account.username}" if account.username else account.first_name or account.phone or f"#{account.id}"


# ---- one member: what to do ----


@dataclass(slots=True)
class Plan:
    action: str  # reply / start / react / browse / idle
    partner_id: int | None = None  # TgAccount.id
    reason: str | None = None


async def _count(db: AsyncSession, query) -> int:  # type: ignore[no-untyped-def]
    return int(await db.scalar(query) or 0)


# The per-account counters live in the service (the dialog step spreads lines with them too).
sent_since = service.sent_since
dialogs_started_since = service.dialogs_started_since


async def group_messages_since(db: AsyncSession, group_id: int, since: datetime) -> int:
    return await _count(
        db,
        select(func.count())
        .select_from(InteractionMessage)
        .where(InteractionMessage.group_id == group_id, InteractionMessage.created_at >= since),
    )


async def eligible_accounts(db: AsyncSession, group: InteractionGroup, now: datetime) -> dict[int, TgAccount]:
    """Accounts of the group that can talk now: member active and not paused, account ACTIVE and not paused."""
    ids = [
        m.account_id
        for m in group.members
        if m.status == InteractionMemberStatus.ACTIVE and not (m.paused_until and m.paused_until > now)
    ]
    accounts = await db.scalars(select(TgAccount).where(TgAccount.id.in_(ids)))
    return {
        a.id: a for a in accounts if a.status == AccountStatus.ACTIVE and not (a.paused_until and a.paused_until > now)
    }


async def _active_pairs(db: AsyncSession, group_id: int) -> list[InteractionPair]:
    return list(
        await db.scalars(
            select(InteractionPair).where(
                InteractionPair.group_id == group_id, InteractionPair.status == InteractionPairStatus.ACTIVE
            )
        )
    )


def _partner(pair: InteractionPair, account_id: int) -> int:
    return pair.account_b_id if pair.account_a_id == account_id else pair.account_a_id


async def choose_partner(
    db: AsyncSession,
    group: InteractionGroup,
    account_id: int,
    eligible: dict[int, TgAccount],
    active: list[InteractionPair],
    rng: random.Random,
    max_dialogs: int | None = None,
) -> int | None:
    """A partner for a new dialog: not already talking with the account, not over the active-dialog limit,
    preferring those the account has not talked with for the longest time (rotation keeps load linear)."""
    if max_dialogs is None:
        max_dialogs = (await account_limits(db))["interaction_max_active_dialogs"]
    load: dict[int, int] = {}
    for pair in active:
        for acc in (pair.account_a_id, pair.account_b_id):
            load[acc] = load.get(acc, 0) + 1
    busy_with_me = {_partner(p, account_id) for p in active if account_id in (p.account_a_id, p.account_b_id)}
    candidates = [
        acc for acc in eligible if acc != account_id and acc not in busy_with_me and load.get(acc, 0) < max_dialogs
    ]
    if not candidates:
        return None
    other = func.coalesce(func.nullif(InteractionPair.account_a_id, account_id), InteractionPair.account_b_id)
    rows = await db.execute(
        select(other, func.max(InteractionPair.created_at))
        .where(
            InteractionPair.group_id == group.id,
            or_(InteractionPair.account_a_id == account_id, InteractionPair.account_b_id == account_id),
        )
        .group_by(other)
    )
    last_talk = {partner_id: when for partner_id, when in rows}
    oldest = datetime.min.replace(tzinfo=UTC)
    candidates.sort(key=lambda acc: (last_talk.get(acc) or oldest, rng.random()))
    return rng.choice(candidates[:3])


async def plan_action(
    db: AsyncSession,
    group: InteractionGroup,
    member: InteractionMember,
    now: datetime | None = None,
    rng: random.Random | None = None,
) -> Plan:
    """Decide the member's next action (no Telegram calls). Closes stale dialogs on the way."""
    now, rng = now or _now(), rng or random.Random()
    limits = await account_limits(db)  # the owner's values from the admin area over the `.env` defaults
    eligible = await eligible_accounts(db, group, now)
    me = member.account_id
    if me not in eligible:
        return Plan("idle", reason="ACCOUNT_NOT_AVAILABLE")

    active = await _active_pairs(db, group.id)
    for pair in active:
        if pair.last_message_at and now - pair.last_message_at > STALE_DIALOG:
            pair.status, pair.closed_at = InteractionPairStatus.CLOSED, now
    active = [p for p in active if p.status == InteractionPairStatus.ACTIVE]
    mine = [p for p in active if me in (p.account_a_id, p.account_b_id)]

    over_day = await sent_since(db, me, now - timedelta(days=1)) >= limits["interaction_max_messages_per_day"]
    over_hour = await sent_since(db, me, now - timedelta(hours=1)) >= limits["interaction_max_messages_per_hour"]
    group_full = (
        await group_messages_since(db, group.id, now - timedelta(days=1))
        >= (limits["interaction_max_messages_per_group_day"])
    )
    can_write = not (over_day or over_hour or group_full)
    pair_actions = len(eligible) >= 2  # dialogs need at least two available accounts
    # Why the account may not write now, shown on the group page: the first limit in the way.
    blocked = "LIMIT_DAY" if over_day else "LIMIT_HOUR" if over_hour else "GROUP_LIMIT" if group_full else None

    if pair_actions:
        waiting = sorted(
            (p for p in mine if p.last_sender_id not in (None, me) and _partner(p, me) in eligible),
            key=lambda p: p.last_message_at or now,
        )
        full = len(mine) >= limits["interaction_max_active_dialogs"]
        started = await dialogs_started_since(db, me, now - timedelta(days=1))
        new_dialog_ok = can_write and not full and started < limits["interaction_max_new_dialogs_per_day"]
        if blocked is None and not new_dialog_ok:
            blocked = "ACTIVE_DIALOGS" if full else "NEW_DIALOGS_DAY"
        budget = await service.line_budget(db, me, now)

        async def start() -> Plan | None:
            partner = await choose_partner(
                db, group, me, eligible, active, rng, limits["interaction_max_active_dialogs"]
            )
            return Plan("start", partner) if partner is not None else None

        if waiting and budget.save_for_starts:
            # Only the lines kept for its own new dialogs are left: a waiting dialog gets a reaction and ends
            # without an answer, so the reserve is not spent on goodbyes.
            waiting[0].status, waiting[0].closed_at = InteractionPairStatus.CLOSED, now
            return Plan("react", _partner(waiting[0], me), reason="SAVING_FOR_NEW_DIALOGS")
        if waiting and over_day:
            # No lines left today: react and end the dialog, so it does not hold the partner's slot of active
            # dialogs (the partner could not start new ones).
            waiting[0].status, waiting[0].closed_at = InteractionPairStatus.CLOSED, now
            return Plan("react", _partner(waiting[0], me), reason="LIMIT_DAY")
        if waiting and new_dialog_ok and rng.random() < START_BEFORE_REPLY_CHANCE:
            # Starts are spread over the day instead of waiting until no dialog needs an answer (otherwise they pile
            # up at its end and some never happen); the waiting partner is answered on the next step.
            if (plan := await start()) is not None:
                return plan
        if waiting:
            partner = _partner(waiting[0], me)
            if not can_write or rng.random() < REACT_ONLY_CHANCE:
                return Plan("react", partner, reason=blocked if not can_write else None)
            return Plan("reply", partner)

        # With browsing off (ADR-037) a free step is a new dialog whenever one is allowed; so it is when only the
        # lines kept for new dialogs are left (the account must still start them today).
        start_chance = START_WEIGHT / (START_WEIGHT + BROWSE_WEIGHT)
        if new_dialog_ok and (not group.browse_enabled or budget.save_for_starts or rng.random() < start_chance):
            if (plan := await start()) is not None:
                return plan
            blocked = "NO_FREE_PARTNER"  # the others are all talking with it already or have their dialogs full
    if not group.browse_enabled:
        return Plan("idle", reason=(blocked or "BROWSE_OFF") if pair_actions else "SINGLE_ACCOUNT")
    return Plan("browse", reason=blocked if pair_actions else "SINGLE_ACCOUNT")


def next_action_time(group: InteractionGroup, now: datetime, rng: random.Random) -> datetime:
    return now + _uniform_minutes(rng, pace(group).action_minutes)


def partner_reply_time(group: InteractionGroup, now: datetime, rng: random.Random) -> datetime:
    return now + _uniform_minutes(rng, pace(group).reply_minutes)


def browse_seconds(group: InteractionGroup, rng: random.Random) -> float:
    return rng.uniform(*pace(group).browse_seconds)


def browse_reaction_chance(group: InteractionGroup) -> int:
    """% of looked-at posts liked while browsing: the group's own value, else the one of its intensity."""
    if group.browse_reaction_chance is not None:
        return group.browse_reaction_chance
    return pace(group).browse_reaction_chance


# ---- executing one step ----


SpamReporter = Callable[[int, str], Awaitable[None]]  # (account_id, trigger): queue a @SpamBot check
FLOOD_MARGIN = 60  # seconds on top of a FloodWait before the member acts again


async def run_step(
    db: AsyncSession,
    member_id: int,
    pool: "ClientPool",
    *,
    activity_runner: "ActivityRunner",
    limiter: "ReactionLimiter | None",
    ai_semaphore: asyncio.Semaphore | None = None,
    spam_reporter: SpamReporter | None = None,
    rng: random.Random | None = None,
) -> str:
    """One action of one member (the worker's `interaction_step` job). Telegram errors are handled here (stage 5):
    FloodWait pauses the member, PeerFlood / restriction / likely spam block pause the account and ask @SpamBot,
    a dead session takes the member out of the group. Commits."""
    rng = rng or random.Random()
    member = await db.get(InteractionMember, member_id)
    group = await db.get(InteractionGroup, member.group_id) if member else None
    if member is None or group is None:
        return "noop"
    if group.status != InteractionGroupStatus.ACTIVE or member.status != InteractionMemberStatus.ACTIVE:
        return "noop"
    now = _now()
    leased_until = member.next_action_at  # set by the tick; a partner may move it earlier while this step runs
    plan = await plan_action(db, group, member, now, rng)
    account = await db.get(TgAccount, member.account_id)
    if plan.action == "idle" or account is None:
        member.next_action_at = next_action_time(group, now, rng)
        note_step(member, "idle", plan.reason if account is not None else "ACCOUNT_NOT_AVAILABLE", now)
        await db.commit()
        return f"idle {plan.reason or ''}".strip()
    partner = await db.get(TgAccount, plan.partner_id) if plan.partner_id else None
    picks = None
    if plan.action == "browse":  # the persona's own chats and topics (ADR-037); asked from the AI once per account
        picks = await service.browse_picks(db, account, ai_semaphore=ai_semaphore)
    await db.commit()  # no DB connection is held while waiting for the account (campaign sends go first)

    from app.services.telegram.pool import AccountUnreachable  # the pool imports the services this module uses

    counts: dict[str, int] = {"steps": 1}
    step: str
    note: object = None
    try:
        async with pool.client(account, keep_alive=True) as client:
            if plan.action in ("reply", "start") and partner is not None:
                result = await service.dialog_step(
                    db, group.id, account, partner, client, limiter=limiter, ai_semaphore=ai_semaphore, rng=rng
                )
                outcome = f"{plan.action}: {result.status}"
                step = result.status  # sent / ended / no_peer / ai_error / not_ready
                note = _who(partner) if result.status in ("sent", "ended", "no_peer") else result.code
                counts |= {"reactions": int(result.reacted), "tokens": result.tokens}
                if result.status in ("sent", "ended"):
                    counts |= {"messages": 1, "dialogs_started": int(plan.action == "start")}
                    await db.refresh(account)
                    spam.note_success(account)
                if result.status == "sent":  # the partner answers in a few minutes, so the dialog flows
                    await _wake_partner(db, group, partner.id, rng)
            elif plan.action == "react" and partner is not None:
                result = await service.react_step(db, group.id, account, partner, client, limiter=limiter, rng=rng)
                outcome = f"react: {result.status}"
                step = result.status  # reacted / nothing / no_peer / not_ready
                note = _who(partner) if result.status == "no_peer" else plan.reason
                counts["reactions"] = int(result.reacted)
            else:
                stats = await service.browse_step(
                    activity_runner,
                    client,
                    account,
                    browse_seconds(group, rng),
                    browse_reaction_chance(group),
                    scope=group.browse_scope,
                    picks=picks,
                )
                outcome = f"browse: chats={stats.chats} views={stats.views} reactions={stats.reactions}"
                step, note = "browsed", plan.reason  # the reason it did not write instead, if there was one
                counts |= {"chats": stats.chats, "views": stats.views, "reactions": stats.reactions}
    except tg_errors.FloodWaitError as exc:
        outcome = await _on_flood_wait(db, member_id, account, exc.seconds, spam_reporter)
        step, note = "flood_wait", exc.seconds
        counts["errors"] = 1
    except STOP_SPAM_ERRORS as exc:
        outcome = await _on_restricted(db, account, type(exc).__name__, spam_reporter)
        step, note = "restricted", outcome.removeprefix("restricted ")
        counts["errors"] = 1
    except DEAD_SESSION_ERRORS as exc:
        outcome = await _on_dead(db, member_id, account, type(exc).__name__, pool)
        step, note = "dead", type(exc).__name__
        counts["errors"] = 1
    except tg_errors.RPCError as exc:
        outcome = await _on_rpc_error(db, account, exc, spam_reporter)
        step, note = ("spam_suspected", None) if outcome == "spam_suspected" else ("error", type(exc).__name__)
        counts["errors"] = 1
    except AccountUnreachable:  # its proxy or the network: the account gets its NO_CONNECTION mark from the pool
        outcome, step = "no_connection", "no_connection"
        counts["errors"] = 1

    await record_interaction(db, account.id, group.id, counts)
    member = await db.get(InteractionMember, member_id)
    if member is not None and member.status == InteractionMemberStatus.ACTIVE:
        await db.refresh(member)
        next_at = next_action_time(group, _now(), rng)
        if member.paused_until and member.paused_until > next_at:
            next_at = member.paused_until
        woken = member.next_action_at is not None and member.next_action_at != leased_until
        member.next_action_at = min(member.next_action_at, next_at) if woken else next_at  # type: ignore[type-var]
    if member is not None:
        note_step(member, step, note)
    await db.commit()
    return outcome


# ---- safety (stage 5) ----

STOP_SPAM_ERRORS = (tg_errors.PeerFloodError, tg_errors.UserRestrictedError)
_SPAM_CODES = {"PeerFloodError": "PEER_FLOOD", "UserRestrictedError": "ACCOUNT_RESTRICTED"}


async def _report(spam_reporter: SpamReporter | None, account_id: int, trigger: str) -> None:
    if spam_reporter is not None:
        try:
            await spam_reporter(account_id, trigger)
        except Exception:
            log.exception("Cannot request a spam check of account %s", account_id)


async def _on_flood_wait(
    db: AsyncSession, member_id: int, account: TgAccount, seconds: int, spam_reporter: SpamReporter | None
) -> str:
    """Only this account's interaction pauses; a long FloodWait may be a "mute" lifted by messaging SpamBot."""
    member = await db.get(InteractionMember, member_id)
    if member is not None:
        member.paused_until = _now() + timedelta(seconds=seconds + FLOOD_MARGIN)
    account_event(db, account.id, AccountEventType.FLOOD_WAIT, seconds=seconds, during="interaction")
    await db.commit()
    if spam.flood_needs_check(seconds):
        await _report(spam_reporter, account.id, "interaction" + spam.FLOOD_SUFFIX)
    return f"flood_wait {seconds}"


async def _on_restricted(db: AsyncSession, account: TgAccount, error: str, spam_reporter: SpamReporter | None) -> str:
    """PeerFlood / restriction: the whole account pauses (as in sending) until SpamBot tells the real end."""
    await db.refresh(account)
    code = _SPAM_CODES.get(error, error)
    account.status = AccountStatus.PAUSED
    account.paused_until = max(
        account.paused_until or _now(), _now() + timedelta(hours=get_settings().spam_pause_hours)
    )
    account.last_error = code
    account_event(db, account.id, AccountEventType.ERROR, code=code, during="interaction")
    await db.commit()
    await _report(spam_reporter, account.id, "interaction")
    return f"restricted {code}"


async def _on_dead(db: AsyncSession, member_id: int, account: TgAccount, error: str, pool: "ClientPool") -> str:
    await db.refresh(account)
    account_event(db, account.id, AccountEventType.STATUS_CHANGED, old=account.status, new="dead")
    account.status, account.last_error = AccountStatus.DEAD, error
    member = await db.get(InteractionMember, member_id)
    if member is not None:
        member.status, member.left_reason, member.next_action_at = InteractionMemberStatus.LEFT, "ACCOUNT_DEAD", None
    await db.commit()
    await pool.forget(account.id)
    return f"dead {error}"


async def _on_rpc_error(
    db: AsyncSession, account: TgAccount, exc: tg_errors.RPCError, spam_reporter: SpamReporter | None
) -> str:
    """Other Telegram errors skip the step; bare BadRequests count towards a likely spam block (ADR-019)."""
    await db.refresh(account)
    if spam.note_error(account, exc):
        spam.hold_for_check(db, account, "interaction", exc)
        await db.commit()
        await _report(spam_reporter, account.id, "interaction")
        return "spam_suspected"
    account_event(db, account.id, AccountEventType.ERROR, code=type(exc).__name__, during="interaction",
                  error=str(exc)[:200])  # fmt: skip
    await db.commit()
    return f"error {type(exc).__name__}"


async def record_interaction(db: AsyncSession, account_id: int, group_id: int, counts: dict[str, int]) -> None:
    """One INTERACTION event per account per hour with accumulated counters (not one per action)."""
    hour = _now().replace(minute=0, second=0, microsecond=0)
    event = await db.scalar(
        select(AccountEvent)
        .where(
            AccountEvent.account_id == account_id,
            AccountEvent.type == AccountEventType.INTERACTION,
            AccountEvent.created_at >= hour,
        )
        .order_by(AccountEvent.id.desc())
        .limit(1)
        .with_for_update()
    )
    if event is None or (event.data or {}).get("group") != group_id:
        event = AccountEvent(account_id=account_id, type=AccountEventType.INTERACTION, data={"group": group_id})
        db.add(event)
    data = dict(event.data or {})
    for key, value in counts.items():
        if value:
            data[key] = int(data.get(key, 0)) + int(value)
    event.data = data
    flag_modified(event, "data")


async def _wake_partner(db: AsyncSession, group: InteractionGroup, partner_id: int, rng: random.Random) -> None:
    member = await db.scalar(
        select(InteractionMember).where(
            InteractionMember.group_id == group.id, InteractionMember.account_id == partner_id
        )
    )
    if member is None or member.status != InteractionMemberStatus.ACTIVE:
        return
    reply_at = partner_reply_time(group, _now(), rng)
    if member.next_action_at is None or member.next_action_at > reply_at:
        member.next_action_at = reply_at
