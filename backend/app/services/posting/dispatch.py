"""Live sending (ADR-040): due chats of running campaigns become sends as the accounts get free.

Nothing is planned hours ahead. Every tick each account gets sends only up to the next tick, one per its pace:
`pace = max(the campaign's pause, the account's own interval, 1 h / its hourly limit)`, so the hourly limit spreads the
sends evenly instead of letting them go in a burst and then wait. The pool keeps the same pace when sending
(`planner.send_interval`). An account at its daily limit, on a pause or behind its schedule gets nothing new; its chats
wait (another account of the chat may take them). Campaigns sharing an account take turns, one send each.
"""

import logging
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountChat, Campaign, CampaignDue, CampaignTarget, Chat, Publication, TgAccount
from app.models.enums import CampaignStatus, ChatType, PublicationStatus, SenderMode
from app.services.billing.limits import send_budget
from app.services.posting import limits
from app.services.posting.planner import (
    SKIPPED_KEPT,
    accepts_posts,
    account_available,
    choose_sender,
    comment_range,
    finish_if_done,
    send_pause_range,
    static_candidates,
    target_allowed,
)
from app.services.posting.schedule import TICK_SECONDS
from app.services.settings import account_limits

log = logging.getLogger(__name__)

AHEAD = timedelta(seconds=TICK_SECONDS)  # sends are handed out until the next tick
BEHIND = 2  # an account with this many overdue sends gets nothing new until it catches up
LATE = timedelta(seconds=60)  # a planned send this late is overdue (the account cannot keep up, or it waits a pause)


def pace_seconds(campaign: Campaign, account: TgAccount, kind: str, defaults: Mapping[str, int] | None = None) -> float:
    """Average time between two sends of the account in this campaign (see the module docstring)."""
    lo, hi = send_pause_range(campaign)
    return max((lo + hi) / 2, float(account.send_interval_seconds or 0), limits.hourly_floor(account, kind, defaults))


@dataclass
class DispatchResult:
    created: int = 0
    dropped: int = 0
    finished: int = 0


async def dispatch(db: AsyncSession, now: datetime) -> DispatchResult:
    """Hand due chats to free accounts. Caller commits. Campaign rows are locked, so pausing / stopping a campaign
    waits for this and then skips what was handed out."""
    result = DispatchResult()
    campaigns = {
        c.id: c
        for c in await db.scalars(
            select(Campaign)
            .where(
                Campaign.status == CampaignStatus.ACTIVE,
                or_(Campaign.ends_at.is_(None), Campaign.ends_at > now),  # past its end nothing more is handed out
                exists().where(CampaignDue.campaign_id == Campaign.id),
            )
            .order_by(Campaign.id)
            .with_for_update(skip_locked=True)
        )
    }
    if campaigns:
        await _hand_out(db, campaigns, now, result)
    result.finished = await _finish_done(db)
    return result


async def _hand_out(db: AsyncSession, campaigns: dict[int, Campaign], now: datetime, result: DispatchResult) -> None:
    dues = list(
        await db.scalars(
            select(CampaignDue)
            .where(CampaignDue.campaign_id.in_(list(campaigns)))
            .order_by(CampaignDue.due_since, CampaignDue.id)
        )
    )
    account_ids = {ca.account_id for c in campaigns.values() for ca in c.accounts}
    accounts = {a.id: a for a in await db.scalars(select(TgAccount).where(TgAccount.id.in_(account_ids)))}
    chat_ids = {d.chat_id for d in dues}
    chats = {c.id: c for c in await db.scalars(select(Chat).where(Chat.id.in_(chat_ids)))}
    links = {
        (link.account_id, link.chat_id): link
        for link in await db.scalars(
            select(AccountChat).where(AccountChat.account_id.in_(account_ids), AccountChat.chat_id.in_(chat_ids))
        )
    }
    targets: dict[tuple[int, int], CampaignTarget] = {(t.campaign_id, t.chat_id): t for c in campaigns.values()
                                                       for t in c.targets}  # fmt: skip
    ids = list(accounts)
    last, overdue, load = await _queue_state(db, ids, now)
    used = await limits.usage(db, ids, now, include_planned=True)
    defaults = await account_limits(db)  # the owner's values from the admin area (ADR-040)
    rooms: dict[int, int | None] = {}
    for user_id in {c.user_id for c in campaigns.values()}:
        budget = await send_budget(db, user_id, now)
        rooms[user_id] = 0 if budget.blocked else budget.room

    def slot(account: TgAccount, campaign: Campaign, kind: str) -> datetime | None:
        """When the account would make its next send, or None if it can take nothing now."""
        if not account_available(account, now) or overdue.get(account.id, 0) >= BEHIND:
            return None
        if not limits.can_send(account, kind, used, defaults):
            return None
        previous = last.get(account.id)
        if previous is None:
            return now
        at = max(now, previous + timedelta(seconds=pace_seconds(campaign, account, kind, defaults)))
        return at if at <= now + AHEAD else None

    drops: dict[int, list[tuple[int, str]]] = defaultdict(list)

    async def drop(due: CampaignDue, reason: str | None) -> None:
        result.dropped += 1
        if reason:
            drops[due.campaign_id].append((due.chat_id, reason))
        await db.delete(due)

    async def serve(due: CampaignDue) -> bool:
        campaign = campaigns[due.campaign_id]
        target = targets.get((campaign.id, due.chat_id))
        chat = chats.get(due.chat_id)
        if target is None or not target.enabled or chat is None or not target_allowed(campaign.target_mode, chat.type):
            await drop(due, None)  # the chat was removed from the campaign meanwhile
            return False
        if not accepts_posts(chat):
            await drop(due, "COMMENTS_DISABLED")
            return False
        own = [ca.account_id for ca in campaign.accounts
               if (a := accounts.get(ca.account_id)) is not None and a.user_id == campaign.user_id]  # fmt: skip
        if due.account_id is not None and due.account_id not in own:
            await drop(due, None)  # the account was taken out of the campaign meanwhile
            return False
        candidates = static_candidates(due.chat_id, own, accounts, links)
        if due.account_id is not None:
            candidates = [due.account_id] if due.account_id in candidates else []
        if not candidates:
            await drop(due, "NO_AVAILABLE_ACCOUNT")
            return False
        room = rooms[campaign.user_id]
        if room is not None and room <= 0:
            return False  # the plan's daily limit: the chat waits
        kind = limits.kind_of(chat)
        slots = {a: at for a in candidates if (at := slot(accounts[a], campaign, kind)) is not None}
        if due.account_id is not None:
            sender = due.account_id if slots else None
        else:
            ready = list(slots)
            if campaign.sender_mode == SenderMode.FIXED and target.account_id in candidates:
                ready = [target.account_id] if target.account_id in slots else []  # wait for the chosen account
            sender = choose_sender(campaign.sender_mode, ready, fixed=target.account_id, last=target.last_account_id,
                                   allow_fallback=campaign.allow_fallback, load=load)  # fmt: skip
        if sender is None:
            return False  # every account of the chat is busy, paused or at its limit: the chat waits
        at = slots[sender]
        # A channel with a range of posts (owner, 2026-11-21): a comment under each post of it, one after another at
        # the account's pace; a single post otherwise.
        offsets: list[int | None] = [None]
        if chat.type == ChatType.CHANNEL:
            first, final = comment_range(campaign, target)
            if final > first:
                offsets = list(range(first, final + 1))
        if room is not None:
            offsets = offsets[: max(room, 1)]
        step = timedelta(seconds=pace_seconds(campaign, accounts[sender], kind, defaults))
        for i, offset in enumerate(offsets):
            db.add(Publication(user_id=campaign.user_id, campaign_id=campaign.id, account_id=sender,
                               chat_id=due.chat_id, post_id=due.post_id, scheduled_at=at + step * i,
                               comment_offset=offset, status=PublicationStatus.PENDING))  # fmt: skip
        made = len(offsets)
        await db.delete(due)
        target.last_account_id = sender
        last[sender] = at + step * (made - 1)
        load[sender] = load.get(sender, 0) + made
        counter = used.setdefault((sender, kind), limits.Used())
        counter.hour += made
        counter.day += made
        if room is not None:
            rooms[campaign.user_id] = room - made
        result.created += made
        return True

    # Campaigns take turns: one send each per pass, so a long round of one does not hold back the others.
    queues: dict[int, list[CampaignDue]] = defaultdict(list)
    for due in dues:
        queues[due.campaign_id].append(due)
    position = dict.fromkeys(queues, 0)
    active = list(queues)
    while active:
        for campaign_id in list(active):
            queue, served = queues[campaign_id], False
            while position[campaign_id] < len(queue) and not served:
                served = await serve(queue[position[campaign_id]])
                position[campaign_id] += 1
            if not served:
                active.remove(campaign_id)

    for campaign_id, dropped in drops.items():
        campaign = campaigns[campaign_id]
        report = dict(campaign.last_run_result or {})
        kept = list(report.get("skipped", []))
        kept += [{"chat_id": c, "reason": r} for c, r in dropped][: max(0, SKIPPED_KEPT - len(kept))]
        report["skipped"], report["skipped_total"] = kept, int(report.get("skipped_total", 0)) + len(dropped)
        campaign.last_run_result = report
    await db.flush()


async def _queue_state(
    db: AsyncSession, account_ids: list[int], now: datetime
) -> tuple[dict[int, datetime], dict[int, int], dict[int, int]]:
    """Per account: its latest send (planned or made in the last day: the next one comes a pace later), how many
    planned sends are overdue, how many wait in all (pending / retry)."""
    if not account_ids:
        return {}, {}, {}
    pending = Publication.status == PublicationStatus.PENDING
    waiting = Publication.status.in_([PublicationStatus.PENDING, PublicationStatus.RETRY])
    sent = (Publication.status == PublicationStatus.SENT) & (Publication.sent_at >= now - limits.DAY)
    rows = await db.execute(
        select(
            Publication.account_id,
            func.max(Publication.scheduled_at).filter(pending),
            func.max(Publication.sent_at).filter(sent),
            func.count().filter(pending, Publication.scheduled_at <= now - LATE),
            func.count().filter(waiting),
        )
        .where(Publication.account_id.in_(account_ids), waiting | sent)
        .group_by(Publication.account_id)
    )
    last, overdue, load = {}, {}, {}
    for account_id, planned, made, late, total in rows:
        latest = max((t for t in (planned, made) if t is not None), default=None)
        if latest is not None:
            last[account_id] = latest
        overdue[account_id], load[account_id] = late, total
    return last, overdue, load


async def _finish_done(db: AsyncSession) -> int:
    """Active campaigns without further runs whose last chat is sent become FINISHED."""
    finished = 0
    for campaign in await db.scalars(
        select(Campaign)
        .where(Campaign.status == CampaignStatus.ACTIVE, Campaign.next_run_at.is_(None))
        .with_for_update(skip_locked=True)
    ):
        finished += await finish_if_done(db, campaign)
    return finished
