"""Turns due campaigns into Publications: picks the post and the sending account for every target."""

import logging
import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import AccountChat, Campaign, CampaignTarget, Chat, Post, Publication, TgAccount
from app.models.enums import (
    AccountStatus,
    CampaignAiMode,
    CampaignStatus,
    ChatType,
    PostRotation,
    PublicationStatus,
    SenderMode,
    TargetMode,
)
from app.services.billing.limits import PLAN_LIMIT, send_budget
from app.services.posting import ai_campaign, limits
from app.services.posting.schedule import ScheduleError, next_run

log = logging.getLogger(__name__)

DUE_TOLERANCE = timedelta(seconds=2)  # a run due a moment after the tick is taken by this tick
# A planned send still waiting this long after its time means the account cannot keep up (or the worker is down):
# the account gets no new sends from this campaign until it has caught up, so a queue never piles up.
BACKLOG_GRACE = timedelta(seconds=60)


SKIPPED_KEPT = 300  # reasons kept per run for the panel (a campaign may have thousands of targets)


@dataclass
class PlanResult:
    campaign_id: int
    created: int = 0
    skipped: list[tuple[int, str]] = field(default_factory=list)  # (chat_id, reason)

    def summary(self, now: datetime) -> dict[str, object]:
        return {
            "at": now.isoformat(),
            "created": self.created,
            "skipped": [{"chat_id": c, "reason": r} for c, r in self.skipped[:SKIPPED_KEPT]],
            "skipped_total": len(self.skipped),
        }


def _now() -> datetime:
    return datetime.now(UTC)


def target_allowed(mode: TargetMode, chat_type: ChatType) -> bool:
    is_channel = chat_type == ChatType.CHANNEL
    return mode == TargetMode.MIXED or (mode == TargetMode.CHANNELS) == is_channel


def send_pause_range(campaign: Campaign) -> tuple[float, float]:
    """Pause between two sends of one account in this campaign, seconds: (min, max), never below the global minimum."""
    return pause_range(campaign.pause_min_seconds, campaign.pause_max_seconds, campaign.idle_activity)


def pause_range(lo: int | None, hi: int | None, idle_activity: bool) -> tuple[float, float]:
    """Campaign values win; with idle activity and no own values the activity defaults (30–40 s) are used."""
    settings = get_settings()
    floor = settings.tg_min_send_interval
    if lo is None and hi is None:
        if not idle_activity:
            return floor, floor
        lo, hi = settings.activity_pause_min_seconds, settings.activity_pause_max_seconds
    lo = hi if lo is None else lo
    hi = lo if hi is None else hi
    lo, hi = sorted((float(lo), float(hi)))  # type: ignore[arg-type]
    return max(lo, floor), max(hi, floor)


def send_interval(
    campaign: Campaign | None, rng: random.Random | None = None, account: TgAccount | None = None
) -> float | None:
    """Random pause before this send: the campaign's range, never shorter than the account's own interval
    (None: pool default)."""
    own = float(account.send_interval_seconds or 0) if account is not None else 0.0
    if campaign is None:
        return own or None
    lo, hi = send_pause_range(campaign)
    return max((rng or random).uniform(lo, hi), own)


def accepts_posts(chat: Chat) -> bool:
    """Channels without a discussion group are synced only for idle-time activity: nothing can be posted there."""
    return chat.type != ChatType.CHANNEL or chat.linked_chat_id is not None


def account_available(account: TgAccount, now: datetime) -> bool:
    if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        return False
    return not (account.paused_until and account.paused_until > now)


def choose_sender(
    mode: SenderMode,
    candidates: list[int],
    *,
    fixed: int | None = None,
    last: int | None = None,
    allow_fallback: bool = True,
    load: dict[int, int] | None = None,
) -> int | None:
    """Pick an account id from `candidates` (available campaign accounts that are in the chat, stable order).
    `load` = sends waiting for each account (queued + assigned in this run): ANY takes the least loaded account,
    ROUND_ROBIN the least loaded one in rotation order after the previous sender of this chat. So the chats of one
    run are spread over all accounts and they send in parallel instead of one account taking everything."""
    if not candidates:
        return None
    load = load or {}
    if mode == SenderMode.FIXED:
        if fixed in candidates:
            return fixed
        return min(candidates, key=lambda a: load.get(a, 0)) if allow_fallback else None
    if mode == SenderMode.ROUND_ROBIN and last in candidates and len(candidates) > 1:
        start = candidates.index(last) + 1
        candidates = candidates[start:] + candidates[: start - 1]  # rotation order, without the previous sender
    return min(candidates, key=lambda a: load.get(a, 0))  # ties keep the order: lowest id / rotation


async def overdue_accounts(db: AsyncSession, campaign_id: int, now: datetime) -> set[int]:
    """Accounts of the campaign with a planned send that is long overdue (they cannot keep up with the schedule)."""
    rows = await db.scalars(
        select(Publication.account_id)
        .where(
            Publication.campaign_id == campaign_id,
            Publication.status == PublicationStatus.PENDING,
            Publication.scheduled_at < now - BACKLOG_GRACE,
        )
        .distinct()
    )
    return set(rows)


async def queued_sends(db: AsyncSession, account_ids: list[int]) -> dict[int, int]:
    """Publications waiting to be sent per account (all campaigns)."""
    if not account_ids:
        return {}
    rows = await db.execute(
        select(Publication.account_id, func.count())
        .where(
            Publication.account_id.in_(account_ids),
            Publication.status.in_([PublicationStatus.PENDING, PublicationStatus.RETRY]),
        )
        .group_by(Publication.account_id)
    )
    return {account_id: count for account_id, count in rows}


def pick_post(campaign: Campaign, posts: list[Post]) -> Post | None:
    if not posts:
        return None
    if campaign.post_rotation == PostRotation.RANDOM:
        return random.choice(posts)
    post = posts[campaign.rotation_cursor % len(posts)]
    campaign.rotation_cursor = (campaign.rotation_cursor + 1) % len(posts)
    return post


async def _campaign_context(
    db: AsyncSession, campaign: Campaign
) -> tuple[list[Post], dict[int, TgAccount], dict[int, Chat], dict[tuple[int, int], AccountChat]]:
    post_ids = [cp.post_id for cp in campaign.posts]
    posts_by_id = {p.id: p for p in await db.scalars(select(Post).where(Post.id.in_(post_ids)))}
    posts = [posts_by_id[i] for i in post_ids if i in posts_by_id and not posts_by_id[i].is_blocked]

    account_ids = [ca.account_id for ca in campaign.accounts]
    accounts = {
        a.id: a
        for a in await db.scalars(
            select(TgAccount).where(TgAccount.id.in_(account_ids), TgAccount.user_id == campaign.user_id)
        )
    }
    chat_ids = [t.chat_id for t in campaign.targets]
    chats = {c.id: c for c in await db.scalars(select(Chat).where(Chat.id.in_(chat_ids)))}
    links = {
        (link.account_id, link.chat_id): link
        for link in await db.scalars(
            select(AccountChat).where(AccountChat.account_id.in_(account_ids), AccountChat.chat_id.in_(chat_ids))
        )
    }
    return posts, accounts, chats, links


def candidate_accounts(
    target: CampaignTarget,
    accounts: dict[int, TgAccount],
    links: dict[tuple[int, int], AccountChat],
    now: datetime,
    exclude: set[int] | None = None,
) -> list[int]:
    exclude = exclude or set()
    result = []
    for account_id in sorted(accounts):
        link = links.get((account_id, target.chat_id))
        if (
            account_id not in exclude
            and link is not None
            and link.is_member
            and not link.is_excluded
            and account_available(accounts[account_id], now)
        ):
            result.append(account_id)
    return result


async def plan_campaign(
    db: AsyncSession, campaign: Campaign, now: datetime | None = None, *, maintenance: bool = False
) -> PlanResult:
    """Create Publications for one run of the campaign and move its schedule forward. Caller commits.
    In maintenance mode (ADR-027) the run is skipped: nothing is created, the schedule still moves on, so the
    missed run is not made up afterwards."""
    now = now or _now()
    result = PlanResult(campaign.id)
    # Next run is counted from the scheduled time, not the actual one, so ticks never drift.
    scheduled = campaign.next_run_at or now
    if campaign.ends_at and scheduled > campaign.ends_at:  # run planned after the campaign end: no run
        campaign.next_run_at = None
        campaign.status = CampaignStatus.FINISHED
        return result
    posts, accounts, chats, links = await _campaign_context(db, campaign)
    if maintenance:
        post = None
    elif campaign.ai_mode != CampaignAiMode.OFF:
        # AI campaign (ADR-015): a fresh generated post for every run; without a ready (approved) post the run
        # is postponed — the schedule does not move, the next tick tries again.
        post = await ai_campaign.next_post(db, campaign)
        if post is None:
            result.skipped.append((0, "AI_POST_NOT_READY"))
            campaign.last_run_result = result.summary(now)
            return result
        post.used_at = now
    else:
        post = pick_post(campaign, posts)
    budget = await send_budget(db, campaign.user_id, now)  # plan limit of sends per day (ADR-026)
    room = budget.room
    used = await limits.usage(db, list(accounts), now, include_planned=True)
    load = await queued_sends(db, list(accounts))
    backlog = await overdue_accounts(db, campaign.id, now)
    # Sends of one account are spread over time by its pause, so the worker queues them gradually
    # and every send waits (with idle activity) inside the pool, not in a long queue.
    step = timedelta(seconds=sum(send_pause_range(campaign)) / 2)
    per_sender: dict[int, int] = {}

    if post is None:
        result.skipped.append((0, "MAINTENANCE" if maintenance else "NO_POSTS"))
    else:
        for target in campaign.targets:
            chat = chats.get(target.chat_id)
            if not target.enabled or chat is None:
                continue
            if not target_allowed(campaign.target_mode, chat.type):
                continue
            if not accepts_posts(chat):
                result.skipped.append((target.chat_id, "COMMENTS_DISABLED"))
                continue
            if room is not None and room <= 0:
                result.skipped.append((target.chat_id, budget.blocked or PLAN_LIMIT))
                continue
            candidates = candidate_accounts(target, accounts, links, now)
            if candidates and all(a in backlog for a in candidates):
                result.skipped.append((target.chat_id, "RUN_BACKLOG"))
                continue
            candidates = [a for a in candidates if a not in backlog]
            kind = limits.kind_of(chat)
            free = [a for a in candidates if limits.can_send(accounts[a], kind, used)]
            if candidates and not free:
                result.skipped.append((target.chat_id, "ACCOUNT_LIMIT"))
                continue
            candidates = free
            sender = choose_sender(
                campaign.sender_mode,
                candidates,
                fixed=target.account_id,
                last=target.last_account_id,
                allow_fallback=campaign.allow_fallback,
                load=load,
            )
            if sender is None:
                result.skipped.append((target.chat_id, "NO_AVAILABLE_ACCOUNT"))
                continue
            target.last_account_id = sender
            load[sender] = load.get(sender, 0) + 1
            counter = used.setdefault((sender, kind), limits.Used())
            counter.hour += 1
            counter.day += 1
            order = per_sender[sender] = per_sender.get(sender, -1) + 1
            sender_step = max(step, timedelta(seconds=accounts[sender].send_interval_seconds or 0))
            db.add(
                Publication(
                    user_id=campaign.user_id,
                    campaign_id=campaign.id,
                    account_id=sender,
                    chat_id=target.chat_id,
                    post_id=post.id,
                    scheduled_at=now + order * sender_step,
                    status=PublicationStatus.PENDING,
                )
            )
            result.created += 1
            if room is not None:
                room -= 1

    campaign.last_run_at = now
    campaign.last_run_result = result.summary(now)
    try:
        campaign.next_run_at = next_run(
            campaign.schedule_type,
            now,
            run_at=campaign.run_at,
            interval_seconds=campaign.interval_seconds,
            cron=campaign.cron,
            timezone=campaign.timezone,
            starts_at=campaign.starts_at,
            ends_at=campaign.ends_at,
            last_run_at=scheduled,
        )
    except ScheduleError as exc:
        log.warning("Campaign %s has invalid schedule: %s", campaign.id, exc)
        campaign.next_run_at = None
    if campaign.next_run_at is None:
        campaign.status = CampaignStatus.FINISHED
    return result


async def due_campaigns(db: AsyncSession, now: datetime, limit: int = 50) -> list[Campaign]:
    """Active campaigns whose time has come. Rows are locked so parallel ticks never plan the same run twice."""
    stmt = (
        select(Campaign)
        .where(Campaign.status == CampaignStatus.ACTIVE, Campaign.next_run_at <= now + DUE_TOLERANCE)
        .order_by(Campaign.next_run_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    return list(await db.scalars(stmt))


async def fallback_publication(
    db: AsyncSession, failed: Publication, now: datetime | None = None
) -> Publication | None:
    """After a chat/account-level failure, retry the same post in the same chat from another campaign account."""
    if failed.campaign_id is None:
        return None
    campaign = await db.get(Campaign, failed.campaign_id)
    if campaign is None or not campaign.allow_fallback or campaign.status != CampaignStatus.ACTIVE:
        return None
    target = next((t for t in campaign.targets if t.chat_id == failed.chat_id), None)
    if target is None:
        return None
    now = now or _now()
    tried = set(
        await db.scalars(
            select(Publication.account_id).where(
                Publication.campaign_id == campaign.id,
                Publication.chat_id == failed.chat_id,
                Publication.post_id == failed.post_id,
                Publication.created_at >= (campaign.last_run_at or failed.created_at),
            )
        )
    )
    _, accounts, chats, links = await _campaign_context(db, campaign)
    candidates = candidate_accounts(target, accounts, links, now, exclude=tried | {failed.account_id})
    chat = chats.get(failed.chat_id)
    if chat is not None:
        kind = limits.kind_of(chat)
        used = await limits.usage(db, candidates, now, include_planned=True)
        candidates = [a for a in candidates if limits.can_send(accounts[a], kind, used)]
    if not candidates:
        return None
    pub = Publication(
        user_id=failed.user_id,
        campaign_id=campaign.id,
        account_id=candidates[0],
        chat_id=failed.chat_id,
        post_id=failed.post_id,
        scheduled_at=now,
        status=PublicationStatus.PENDING,
    )
    db.add(pub)
    return pub
