"""Runs of campaigns (ADR-040): a run marks the campaign's chats as due; `dispatch.py` turns due chats into sends."""

import logging
import random
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import (
    AccountChat,
    Campaign,
    CampaignDue,
    CampaignRecipient,
    CampaignTarget,
    Chat,
    Post,
    Publication,
    TgAccount,
)
from app.models.enums import (
    AccountStatus,
    CampaignAiMode,
    CampaignStatus,
    ChatType,
    PostRotation,
    PublicationStatus,
    RecipientStatus,
    ScheduleType,
    SenderMode,
    TargetMode,
)
from app.services.billing.limits import SUBSCRIPTION_EXPIRED, send_budget
from app.services.posting import ai_campaign, limits
from app.services.posting.schedule import ScheduleError, next_run
from app.services.settings import account_limits

log = logging.getLogger(__name__)

DUE_TOLERANCE = timedelta(seconds=2)  # a run due a moment after the tick is taken by this tick


SKIPPED_KEPT = 300  # reasons kept per run for the panel (a campaign may have thousands of targets)


@dataclass
class PlanResult:
    campaign_id: int
    created: int = 0  # chats marked due in this run
    skipped: list[tuple[int, str]] = field(default_factory=list)  # (chat_id, reason)
    waiting: int = 0  # chats still due / queued from an earlier run: not added again

    def summary(self, now: datetime) -> dict[str, object]:
        return {
            "at": now.isoformat(),
            "created": self.created,
            "waiting": self.waiting,
            "skipped": [{"chat_id": c, "reason": r} for c, r in self.skipped[:SKIPPED_KEPT]],
            "skipped_total": len(self.skipped),
        }


def _now() -> datetime:
    return datetime.now(UTC)


def comment_range(campaign: Campaign, target: CampaignTarget | None) -> tuple[int, int]:
    """(first, last) post positions a channel is commented under in one run: the channel's own range if it has an
    offset of its own, else the campaign's; a single post when no end is given."""
    if target is not None and target.comment_post_offset:
        first, last = target.comment_post_offset, target.comment_post_offset_to
    else:
        first, last = campaign.comment_post_offset or 1, campaign.comment_post_offset_to
    return first, max(first, last or first)


def target_allowed(mode: TargetMode, chat_type: ChatType) -> bool:
    if mode == TargetMode.DIRECT:
        return False  # a private-messages campaign writes to people, never to chats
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
    campaign: Campaign | None,
    rng: random.Random | None = None,
    account: TgAccount | None = None,
    kind: str | None = None,
    defaults: Mapping[str, int] | None = None,
) -> float | None:
    """Random pause before this send: the campaign's range, never shorter than the account's own interval
    (None: pool default). For a campaign send of `kind` also never shorter than 1 h / the account's hourly limit, so
    the limit spreads the sends evenly instead of a burst and a long wait (ADR-040)."""
    own = float(account.send_interval_seconds or 0) if account is not None else 0.0
    if campaign is None:
        return own or None
    lo, hi = send_pause_range(campaign)
    floor = limits.hourly_floor(account, kind, defaults) if account is not None and kind is not None else 0.0
    return max((rng or random).uniform(lo, hi), own, floor)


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


def static_candidates(
    chat_id: int, account_ids: list[int], accounts: dict[int, TgAccount], links: dict[tuple[int, int], AccountChat]
) -> list[int]:
    """Accounts that can write to the chat at all: in it, not excluded, not dead / disconnected. An account on a pause
    stays a candidate: its sends wait for it (ADR-040)."""
    result = []
    for account_id in sorted(account_ids):
        account = accounts.get(account_id)
        link = links.get((account_id, chat_id))
        if (
            account is not None
            and account.status not in (AccountStatus.DEAD, AccountStatus.DISCONNECTED)
            and link is not None
            and link.is_member
            and not link.is_excluded
        ):
            result.append(account_id)
    return result


async def _waiting(db: AsyncSession, campaign_id: int) -> set[tuple[int, int | None]]:
    """(chat, account) of the campaign still waiting: due in the round or queued (pending / retry). Queued sends are
    keyed both with their account and with None, so classic campaigns (key None) see them too."""
    keys: set[tuple[int, int | None]] = set()
    for chat_id, account_id in await db.execute(
        select(CampaignDue.chat_id, CampaignDue.account_id).where(CampaignDue.campaign_id == campaign_id)
    ):
        keys.add((chat_id, account_id))
        keys.add((chat_id, None))
    for chat_id, account_id in await db.execute(
        select(Publication.chat_id, Publication.account_id).where(
            Publication.campaign_id == campaign_id,
            Publication.status.in_([PublicationStatus.PENDING, PublicationStatus.RETRY]),
        )
    ):
        keys.add((chat_id, account_id))
        keys.add((chat_id, None))
    return keys


async def _last_posts(db: AsyncSession, campaign_id: int, since: datetime) -> dict[tuple[int, int | None], datetime]:
    """When each account last posted (or tried to) to each chat in this campaign since `since` (older ones do not
    matter: the gap has passed); skipped sends do not count."""
    rows = await db.execute(
        select(
            Publication.chat_id,
            Publication.account_id,
            func.max(func.coalesce(Publication.sent_at, Publication.scheduled_at)),
        )
        .where(
            Publication.campaign_id == campaign_id,
            Publication.status != PublicationStatus.SKIPPED,
            Publication.scheduled_at >= since - timedelta(hours=1),  # a send waits its pause at most this long
        )
        .group_by(Publication.chat_id, Publication.account_id)
    )
    last: dict[tuple[int, int | None], datetime] = {}
    for chat_id, account_id, at in rows:
        last[(chat_id, account_id)] = at
        if (chat_id, None) not in last or last[(chat_id, None)] < at:
            last[(chat_id, None)] = at  # any account: for one account per chat
    return last


async def _continuous_ai_post(db: AsyncSession, campaign: Campaign, now: datetime) -> Post | None:
    """A continuous AI campaign takes a fresh post at most once per its gap, not for every send."""
    gap = timedelta(seconds=campaign.interval_seconds or 0)
    current = await db.scalar(
        select(Post)
        .where(Post.campaign_id == campaign.id, Post.used_at.is_not(None), Post.is_blocked.is_(False))
        .order_by(Post.used_at.desc())
        .limit(1)
    )
    if current is not None and current.used_at is not None and current.used_at > now - gap:
        return current
    fresh = await ai_campaign.next_post(db, campaign)
    if fresh is not None:
        fresh.used_at = now
    return fresh


async def finish_if_done(db: AsyncSession, campaign: Campaign) -> bool:
    """An active campaign without further runs becomes FINISHED once nothing of it is due or queued any more."""
    if campaign.status != CampaignStatus.ACTIVE or campaign.next_run_at is not None:
        return False
    due = await db.scalar(select(CampaignDue.id).where(CampaignDue.campaign_id == campaign.id).limit(1))
    queued = await db.scalar(
        select(Publication.id)
        .where(
            Publication.campaign_id == campaign.id,
            Publication.status.in_([PublicationStatus.PENDING, PublicationStatus.RETRY]),
        )
        .limit(1)
    )
    people = None
    if campaign.direct_enabled:  # private messages still to write (ADR-044)
        people = await db.scalar(
            select(CampaignRecipient.id)
            .where(
                CampaignRecipient.campaign_id == campaign.id,
                CampaignRecipient.status.in_([RecipientStatus.PENDING, RecipientStatus.QUEUED]),
            )
            .limit(1)
        )
    if due is None and queued is None and people is None:
        campaign.status = CampaignStatus.FINISHED
        return True
    return False


def _move_schedule(campaign: Campaign, now: datetime, scheduled: datetime) -> None:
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


async def plan_campaign(
    db: AsyncSession, campaign: Campaign, now: datetime | None = None, *, maintenance: bool = False
) -> PlanResult:
    """One run of the campaign (ADR-040): marks its chats as due (`CampaignDue`) and moves the schedule forward; the
    dispatcher hands the due chats to the accounts as they become free. A chat still due or queued from an earlier run
    is not added again. With sender mode ALL a chat is due for each campaign account in it, otherwise for one account
    (the dispatcher picks it). A continuous campaign runs every tick and marks a chat due once the gap since the last
    post there (of that account with ALL, of any account otherwise) has passed. Caller commits.
    In maintenance mode (ADR-027) the run is skipped: nothing is marked, the schedule still moves on."""
    now = now or _now()
    result = PlanResult(campaign.id)
    # Next run is counted from the scheduled time, not the actual one, so ticks never drift.
    scheduled = campaign.next_run_at or now
    continuous = campaign.schedule_type == ScheduleType.CONTINUOUS  # INTERVAL (legacy): a round every N, no gap
    every = campaign.sender_mode == SenderMode.ALL
    if campaign.ends_at and scheduled > campaign.ends_at:  # run planned after the campaign end: no run
        campaign.next_run_at = None
        await finish_if_done(db, campaign)
        return result
    posts, accounts, chats, links = await _campaign_context(db, campaign)
    budget = await send_budget(db, campaign.user_id, now)  # an ended subscription marks nothing (ADR-026)

    new: list[tuple[int, int | None]] = []  # (chat, account) to mark due
    if maintenance:
        result.skipped.append((0, "MAINTENANCE"))
    else:
        waiting = await _waiting(db, campaign.id)
        gap = timedelta(seconds=campaign.interval_seconds or 0)
        last = await _last_posts(db, campaign.id, now - gap) if continuous else {}
        account_ids = list(accounts)
        for target in campaign.targets:
            chat = chats.get(target.chat_id)
            if not target.enabled or chat is None or not target_allowed(campaign.target_mode, chat.type):
                continue
            if not accepts_posts(chat):
                result.skipped.append((target.chat_id, "COMMENTS_DISABLED"))
                continue
            if budget.blocked == SUBSCRIPTION_EXPIRED:
                result.skipped.append((target.chat_id, SUBSCRIPTION_EXPIRED))
                continue
            candidates = static_candidates(target.chat_id, account_ids, accounts, links)
            if not candidates:
                result.skipped.append((target.chat_id, "NO_AVAILABLE_ACCOUNT"))
                continue
            for account_id in candidates if every else [None]:
                if (target.chat_id, account_id) in waiting:
                    result.waiting += 1
                elif continuous and (at := last.get((target.chat_id, account_id))) and at > now - gap:
                    continue  # this account posted here recently
                else:
                    new.append((target.chat_id, account_id))

    if new:
        if campaign.ai_mode != CampaignAiMode.OFF:
            # AI campaign (ADR-015): a fresh generated post for every run (continuous: once per gap); without a ready
            # (approved) post the run is postponed — the schedule does not move, the next tick tries again.
            post = await (_continuous_ai_post(db, campaign, now) if continuous else ai_campaign.next_post(db, campaign))
            if post is None:
                result.skipped.append((0, "AI_POST_NOT_READY"))
                campaign.last_run_result = result.summary(now)
                return result
            post.used_at = post.used_at or now
            chosen = [post] * len(new)
        elif posts:
            first = pick_post(campaign, posts)
            # A classic run sends one post everywhere; a continuous campaign rotates the posts send by send.
            chosen = [first, *(pick_post(campaign, posts) for _ in new[1:])] if continuous else [first] * len(new)
        else:
            chosen = []
            result.skipped.append((0, "NO_POSTS"))
        for (chat_id, account_id), post in zip(new, chosen, strict=False):
            db.add(CampaignDue(campaign_id=campaign.id, chat_id=chat_id, account_id=account_id, post_id=post.id,
                               due_since=now))  # fmt: skip
            result.created += 1
    elif not maintenance and not posts and campaign.ai_mode == CampaignAiMode.OFF:
        result.skipped.append((0, "NO_POSTS"))

    campaign.last_run_at = now
    # A continuous campaign runs every tick: its report changes only when something happened.
    if not continuous or result.created or result.skipped != _stored_skips(campaign):
        campaign.last_run_result = result.summary(now)
    _move_schedule(campaign, now, scheduled)
    await finish_if_done(db, campaign)
    return result


def _stored_skips(campaign: Campaign) -> list[tuple[int, str]]:
    stored = campaign.last_run_result or {}
    return [(s["chat_id"], s["reason"]) for s in stored.get("skipped", [])]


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
        defaults = await account_limits(db)
        candidates = [a for a in candidates if limits.can_send(accounts[a], kind, used, defaults)]
    if not candidates:
        return None
    pub = Publication(
        user_id=failed.user_id,
        campaign_id=campaign.id,
        account_id=candidates[0],
        chat_id=failed.chat_id,
        post_id=failed.post_id,
        comment_offset=failed.comment_offset,  # the same post of a range
        scheduled_at=now,
        status=PublicationStatus.PENDING,
    )
    db.add(pub)
    return pub
