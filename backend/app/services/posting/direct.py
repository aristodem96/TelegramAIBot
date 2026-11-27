"""Private messages to a list of people (ADR-044): reading the pasted list, and planning who writes to whom and when.

Strangers are limited by Telegram much harder than groups, so everything here is careful: each person gets the
campaign's post ONCE, an account writes at most `per_hour` / `per_day` private messages (its own limits over the
defaults 5 / 20), the sends of an account are spaced, and the plan's daily limit of private messages is kept.

A campaign's plan is made a little ahead (`HORIZON`): the dispatcher gives the next people to the accounts that are
free, so a paused or dead account never holds people back (they go back to the pool and another account takes them)."""

import random
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Campaign, CampaignRecipient, Post, TgAccount
from app.models.enums import AccountStatus, CampaignStatus, LimitKind, RecipientStatus
from app.services.billing import limits as plan_limits
from app.services.billing import usage as plan_usage
from app.services.billing.subscription import get_entitlement
from app.services.posting import limits as account_limits_service
from app.services.posting.limits import DAY, DIRECT, HOUR, Limits, Used, limits_for, next_slot, within
from app.services.posting.planner import pick_post
from app.services.settings import account_limits
from app.services.telegram.sent_check import not_in_flight

MAX_RECIPIENTS = 5000  # in one campaign
DEFAULT_PAUSE = (60, 120)  # seconds between two private messages of one account, when the campaign gives none
HORIZON = timedelta(minutes=30)  # the plan is made this far ahead
STUCK_AFTER = timedelta(minutes=30)  # a person queued this long ago and not sent: the send did not happen, plan again
PER_RUN = 200  # people planned per campaign per tick

_USERNAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{4,31}$")
_LINK = re.compile(r"^(?:https?://)?(?:t|telegram)\.me/([A-Za-z0-9_]+)/?$", re.IGNORECASE)
_PHONE_LINE = re.compile(r"^\+[\d\s().-]{7,24}$")
_SPLIT = re.compile(r"[\s,;]+")


@dataclass(slots=True)
class Parsed:
    kind: str  # username / phone
    value: str
    raw: str


@dataclass(slots=True)
class ParseResult:
    valid: list[Parsed] = field(default_factory=list)
    duplicates: int = 0  # the same person more than once in the text
    rejected: list[tuple[str, str]] = field(default_factory=list)  # (what was written, code)


def _phone(text: str) -> str | None:
    digits = re.sub(r"\D", "", text)
    return f"+{digits}" if 7 <= len(digits) <= 15 else None


def parse_recipients(text: str) -> ParseResult:
    """@username, t.me/username, a bare username, or +phone, one or several per line (commas, semicolons, spaces).
    A bare number is refused: an account can write to a Telegram id only if it has met the person, which a pasted id
    never guarantees. Duplicates inside the text are dropped."""
    result = ParseResult()
    seen: set[tuple[str, str]] = set()

    def add(kind: str, value: str, raw: str) -> None:
        key = (kind, value)
        if key in seen:
            result.duplicates += 1
            return
        seen.add(key)
        result.valid.append(Parsed(kind, value, raw[:128]))

    parts = [part.strip() for line in text.splitlines() for part in re.split(r"[,;]", line)]
    for line in parts:
        if not line:
            continue
        if _PHONE_LINE.match(line):  # "+380 50 111 22 33" is one phone, not four words
            phone = _phone(line)
            add("phone", phone, line) if phone else result.rejected.append((line[:128], "INVALID"))
            continue
        for token in _SPLIT.split(line):
            if not token:
                continue
            if token.startswith("+"):
                phone = _phone(token)
                add("phone", phone, token) if phone else result.rejected.append((token[:128], "INVALID"))
                continue
            if token.isdigit():
                result.rejected.append((token[:128], "ID_NOT_SUPPORTED"))
                continue
            link = _LINK.match(token)
            name = link.group(1) if link else token.removeprefix("@")
            if _USERNAME.match(name):
                add("username", name.lower(), token)
            else:
                result.rejected.append((token[:128], "INVALID"))
    return result


@dataclass(slots=True)
class AddReport:
    added: int = 0
    duplicates: int = 0  # already in the list (or twice in the text)
    rejected: list[tuple[str, str]] = field(default_factory=list)
    total: int = 0  # in the campaign now


async def add_recipients(db: AsyncSession, campaign: Campaign, text: str) -> AddReport:
    """Add the people of the pasted text that are not in the campaign's list yet. Caller commits."""
    parsed = parse_recipients(text)
    report = AddReport(duplicates=parsed.duplicates, rejected=parsed.rejected)
    have = {(k, v) for k, v in await db.execute(
        select(CampaignRecipient.kind, CampaignRecipient.value).where(CampaignRecipient.campaign_id == campaign.id)
    )}  # fmt: skip
    room = MAX_RECIPIENTS - len(have)
    for item in parsed.valid:
        if (item.kind, item.value) in have:
            report.duplicates += 1
        elif room <= 0:
            report.rejected.append((item.raw, "LIMIT"))
        else:
            db.add(CampaignRecipient(campaign_id=campaign.id, kind=item.kind, value=item.value, raw=item.raw))
            have.add((item.kind, item.value))
            report.added += 1
            room -= 1
    report.total = len(have)
    campaign.recipients_total = report.total
    await db.flush()
    return report


async def counts(db: AsyncSession, campaign_id: int) -> dict[str, int]:
    rows = await db.execute(
        select(CampaignRecipient.status, func.count())
        .where(CampaignRecipient.campaign_id == campaign_id)
        .group_by(CampaignRecipient.status)
    )
    out = {status.value: 0 for status in RecipientStatus}
    for status, n in rows:
        out[status.value] = n
    return out


async def clear_pending(db: AsyncSession, campaign: Campaign) -> int:
    """Remove the people nothing was sent to yet. What was sent stays as the record of it."""
    result = await db.execute(
        select(CampaignRecipient).where(
            CampaignRecipient.campaign_id == campaign.id,
            CampaignRecipient.status.in_([RecipientStatus.PENDING, RecipientStatus.QUEUED]),
        )
    )
    rows = list(result.scalars())
    for row in rows:
        await db.delete(row)
    campaign.recipients_total = max(campaign.recipients_total - len(rows), 0)
    return len(rows)


async def has_open(db: AsyncSession, campaign_id: int) -> bool:
    """Somebody is still to be written to: a campaign with private messages is not finished yet."""
    return (
        await db.scalar(
            select(CampaignRecipient.id)
            .where(
                CampaignRecipient.campaign_id == campaign_id,
                CampaignRecipient.status.in_([RecipientStatus.PENDING, RecipientStatus.QUEUED]),
            )
            .limit(1)
        )
    ) is not None


async def release_queued(db: AsyncSession, campaign_id: int, to: RecipientStatus = RecipientStatus.PENDING) -> int:
    """The campaign was paused (back to the pool) or stopped (skipped): people planned but not written to yet."""
    values: dict[str, object] = {"status": to, "account_id": None, "scheduled_at": None}
    if to == RecipientStatus.SKIPPED:
        values["error_code"] = "CAMPAIGN_STOPPED"
    result = await db.execute(
        update(CampaignRecipient)
        .where(
            CampaignRecipient.campaign_id == campaign_id,
            CampaignRecipient.status.in_([RecipientStatus.QUEUED] if to == RecipientStatus.PENDING else
                                         [RecipientStatus.QUEUED, RecipientStatus.PENDING]),
        )
        .values(**values)
    )  # fmt: skip
    return int(result.rowcount or 0)


# ---- the accounts' limits ----


async def used(db: AsyncSession, account_ids: list[int], now: datetime, *, planned: bool) -> dict[int, list[datetime]]:
    """When each account wrote (and, with `planned`, is going to write) a private message in the last day."""
    if not account_ids:
        return {}
    statuses = [RecipientStatus.SENT, RecipientStatus.QUEUED] if planned else [RecipientStatus.SENT]
    moment = func.coalesce(CampaignRecipient.sent_at, CampaignRecipient.scheduled_at)
    rows = await db.execute(
        select(CampaignRecipient.account_id, moment)
        .where(
            CampaignRecipient.account_id.in_(account_ids), CampaignRecipient.status.in_(statuses), moment >= now - DAY
        )  # fmt: skip
        .order_by(moment)
    )
    out: dict[int, list[datetime]] = {a: [] for a in account_ids}
    for account_id, at in rows:
        out[account_id].append(at)
    return out


def used_now(times: list[datetime], now: datetime) -> Used:
    return Used(hour=sum(1 for t in times if t >= now - HOUR), day=len(times))


async def retry_time(db: AsyncSession, account: TgAccount, now: datetime) -> datetime | None:
    """When the account may write a private message again (the oldest one leaves the full window); None = now."""
    limits = limits_for(account, DIRECT, await account_limits(db))
    times = (await used(db, [account.id], now, planned=False))[account.id]
    if within(limits, used_now(times, now)):
        return None
    candidates = []
    for window, limit in ((HOUR, limits.per_hour), (DAY, limits.per_day)):
        inside = [t for t in times if t >= now - window]
        if limit and len(inside) >= limit:
            candidates.append(inside[0] + window)
    return max(candidates) + timedelta(seconds=5)


# ---- planning ----


def _usable(account: TgAccount, now: datetime) -> bool:
    if account.status == AccountStatus.ACTIVE:
        return True
    return account.status == AccountStatus.PAUSED and (account.paused_until is None or account.paused_until <= now)


async def _release_stuck(db: AsyncSession, now: datetime) -> None:
    """People planned for an account that is no longer usable, or whose time is long gone: plan them again."""
    unusable = select(TgAccount.id).where(~TgAccount.status.in_([AccountStatus.ACTIVE, AccountStatus.PAUSED]))
    await db.execute(
        update(CampaignRecipient)
        .where(CampaignRecipient.status == RecipientStatus.QUEUED)
        .where((CampaignRecipient.account_id.in_(unusable)) | (CampaignRecipient.scheduled_at < now - STUCK_AFTER))
        .values(status=RecipientStatus.PENDING, account_id=None, scheduled_at=None)
    )


async def plan_direct(db: AsyncSession, now: datetime | None = None, rng: random.Random | None = None) -> int:
    """Give the next people of every running campaign to its accounts, each at the first moment its limits allow
    (but not further than `HORIZON` ahead). Returns how many were planned. Caller commits."""
    now = now or datetime.now(UTC)
    rng = rng or random.Random()
    await _release_stuck(db, now)
    campaigns = list(
        await db.scalars(
            select(Campaign)
            .where(
                Campaign.status == CampaignStatus.ACTIVE,
                Campaign.direct_enabled.is_(True),
                Campaign.last_run_at.is_not(None),  # the campaign has started (its first run came)
                Campaign.id.in_(
                    select(CampaignRecipient.campaign_id).where(CampaignRecipient.status == RecipientStatus.PENDING)
                ),
            )
            .with_for_update(skip_locked=True)
        )
    )
    planned = 0
    defaults: Mapping[str, int] | None = None
    for campaign in campaigns:
        if campaign.ends_at and campaign.ends_at <= now:
            continue
        defaults = defaults or await account_limits(db)
        planned += await _plan_campaign(db, campaign, now, rng, defaults)
    return planned


async def _plan_campaign(
    db: AsyncSession, campaign: Campaign, now: datetime, rng: random.Random, defaults: Mapping[str, int]
) -> int:
    account_ids = [ca.account_id for ca in campaign.accounts]
    accounts = {a.id: a for a in await db.scalars(select(TgAccount).where(TgAccount.id.in_(account_ids)))}
    ready = [a for a in accounts.values() if _usable(a, now)]
    post_ids = [cp.post_id for cp in campaign.posts]
    posts = list(await db.scalars(select(Post).where(Post.id.in_(post_ids), Post.is_blocked.is_(False))))
    people = list(
        await db.scalars(
            select(CampaignRecipient)
            .where(CampaignRecipient.campaign_id == campaign.id, CampaignRecipient.status == RecipientStatus.PENDING)
            .order_by(CampaignRecipient.id)
            .limit(PER_RUN)
        )
    )
    if not ready or not posts or not people:
        return 0

    room = None  # the plan's private messages a day that are left (None = no limit)
    if plan_limits.enforced():
        limit = (await get_entitlement(db, campaign.user_id)).limit(LimitKind.DIRECT_PER_DAY)
        if limit is not None:
            room = max(limit - await plan_usage.count_direct(db, campaign.user_id, now, planned=True), 0)

    times = await used(db, [a.id for a in ready], now, planned=True)
    limits: dict[int, Limits] = {a.id: limits_for(a, DIRECT, defaults) for a in ready}
    lo, hi = campaign.pause_min_seconds or DEFAULT_PAUSE[0], campaign.pause_max_seconds or DEFAULT_PAUSE[1]
    planned = 0
    for person in people:
        if room is not None and room <= 0:
            break
        best: tuple[datetime, int] | None = None
        for account in ready:
            last = times[account.id][-1] if times[account.id] else None
            earliest = now if last is None else max(now, last + timedelta(seconds=rng.uniform(lo, hi)))
            slot = next_slot(times[account.id], limits[account.id], earliest)
            if best is None or slot < best[0]:
                best = (slot, account.id)
        if best is None or best[0] > now + HORIZON:
            break
        slot, account_id = best
        post = pick_post(campaign, posts)
        if post is None:
            break
        person.account_id, person.post_id, person.scheduled_at = account_id, post.id, slot
        person.status = RecipientStatus.QUEUED
        times[account_id].append(slot)
        times[account_id].sort()
        planned += 1
        if room is not None:
            room -= 1
    if planned:
        await db.flush()
    return planned


async def due_recipients(
    db: AsyncSession, now: datetime, ahead: timedelta, limit: int = 200
) -> list[CampaignRecipient]:
    """People whose time has come (or comes within `ahead`): the worker sends them."""
    return list(
        await db.scalars(
            select(CampaignRecipient)
            .where(
                CampaignRecipient.status == RecipientStatus.QUEUED,
                CampaignRecipient.scheduled_at <= now + ahead,
                not_in_flight(CampaignRecipient.send_started_at, now),  # its job is alive (ADR-067)
            )
            .order_by(CampaignRecipient.scheduled_at)
            .limit(limit)
        )
    )


def estimate(people: int, accounts: int, limits: Limits, pause: float = float(sum(DEFAULT_PAUSE) / 2)) -> int:
    """About how many seconds `people` private messages take with `accounts` accounts (for the campaign form)."""
    if people <= 0 or accounts <= 0:
        return 0
    per_account = -(-people // accounts)
    return account_limits_service.round_seconds(per_account, pause, limits)
