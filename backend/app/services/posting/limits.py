"""Per-account sending limits: messages to groups and comments under channel posts, per hour and per day,
across all campaigns. Defaults come from settings; an account may have its own values (TgAccount.max_*).

A limit never drops a chat (ADR-040): the dispatcher paces each account at 1 h / its hourly limit at most and hands it
nothing while its daily limit is used up; the chat waits. The publisher checks the real sends again before sending
(`retry_time`). `round_seconds` estimates a round for the campaign form."""

from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import ceil

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Chat, Publication, TgAccount
from app.models.enums import ChatType, PublicationStatus

HOUR, DAY = timedelta(hours=1), timedelta(days=1)
MESSAGE, COMMENT, DIRECT = "message", "comment", "direct"


def kind_of(chat: Chat) -> str:
    """Channel targets are comments under posts; groups get regular messages."""
    return COMMENT if chat.type == ChatType.CHANNEL else MESSAGE


@dataclass(frozen=True, slots=True)
class Limits:
    per_hour: int  # 0 = no limit
    per_day: int


def limits_for(account: TgAccount, kind: str, defaults: Mapping[str, int] | None = None) -> Limits:
    """The account's own limits where set (NULL = the default; 0 = no limit). `defaults` = `settings.account_limits()`
    (the owner's values from the admin area over `.env`); without it the `.env` values are used."""
    settings = get_settings()

    def pick(field: str) -> int:
        own = getattr(account, f"max_{field}")
        if own is not None:
            return int(own)
        key = f"tg_max_{field}"
        return int(defaults[key]) if defaults is not None and key in defaults else int(getattr(settings, key))

    noun = {COMMENT: "comments", DIRECT: "direct"}.get(kind, "messages")
    return Limits(pick(f"{noun}_per_hour"), pick(f"{noun}_per_day"))


@dataclass(slots=True)
class Used:
    hour: int = 0
    day: int = 0


def within(limits: Limits, used: Used) -> bool:
    return (not limits.per_hour or used.hour < limits.per_hour) and (not limits.per_day or used.day < limits.per_day)


def can_send(
    account: TgAccount, kind: str, used: dict[tuple[int, str], Used], defaults: Mapping[str, int] | None = None
) -> bool:
    return within(limits_for(account, kind, defaults), used.get((account.id, kind), Used()))


def hourly_floor(account: TgAccount, kind: str, defaults: Mapping[str, int] | None = None) -> float:
    """The shortest pause the hourly limit allows when sends are spread evenly (ADR-040): 30 an hour -> 120 s."""
    per_hour = limits_for(account, kind, defaults).per_hour
    return 3600 / per_hour if per_hour else 0.0


async def usage(
    db: AsyncSession, account_ids: list[int], now: datetime, *, include_planned: bool
) -> dict[tuple[int, str], Used]:
    """Sends per (account, kind) in the last hour / day. With `include_planned`, publications already planned but
    not sent yet (pending / retry) count too, so one planning run does not overshoot the limit."""
    if not account_ids:
        return {}
    since = now - DAY
    sent = and_(Publication.status == PublicationStatus.SENT, Publication.sent_at >= since)
    planned = and_(
        Publication.status.in_([PublicationStatus.PENDING, PublicationStatus.RETRY]), Publication.created_at >= since
    )
    moment = func.coalesce(Publication.sent_at, Publication.created_at)
    is_comment = Chat.type == ChatType.CHANNEL
    rows = await db.execute(
        select(
            Publication.account_id,
            is_comment,
            func.count(case((moment >= now - HOUR, 1))),
            func.count(),
        )
        .join(Chat, Chat.id == Publication.chat_id)
        .where(Publication.account_id.in_(account_ids), or_(sent, planned) if include_planned else sent)
        .group_by(Publication.account_id, is_comment)
    )
    return {(account_id, COMMENT if comment else MESSAGE): Used(hour, day) for account_id, comment, hour, day in rows}


async def retry_time(db: AsyncSession, account: TgAccount, kind: str, now: datetime) -> datetime | None:
    """When the account may send `kind` again (the oldest send leaves the full window), or None if within limits."""
    from app.services.settings import account_limits

    limits = limits_for(account, kind, await account_limits(db))
    used = (await usage(db, [account.id], now, include_planned=False)).get((account.id, kind), Used())
    if within(limits, used):
        return None
    candidates = []
    for window, limit, count in ((HOUR, limits.per_hour, used.hour), (DAY, limits.per_day, used.day)):
        if limit and count >= limit:
            oldest = await db.scalar(
                select(func.min(Publication.sent_at))
                .join(Chat, Chat.id == Publication.chat_id)
                .where(
                    Publication.account_id == account.id,
                    Publication.status == PublicationStatus.SENT,
                    Publication.sent_at >= now - window,
                    (Chat.type == ChatType.CHANNEL) if kind == COMMENT else (Chat.type != ChatType.CHANNEL),
                )
            )
            candidates.append((oldest or now) + window)
    return max(candidates) + timedelta(seconds=5)


def next_slot(times: list[datetime], limits: Limits, earliest: datetime) -> datetime:
    """The first moment >= `earliest` when one more send fits both windows. `times` (sorted) are the account's sends of
    this kind: done and planned. A window (t - 1 h, t] holding `per_hour` sends is full: the send waits until the oldest
    of them leaves it. Sends planned after `earliest` are not looked at: the planner always appends to the account's
    queue, so there are none."""
    t = earliest
    while True:
        moved = False
        for window, limit in ((HOUR, limits.per_hour), (DAY, limits.per_day)):
            if not limit:
                continue
            end = bisect_right(times, t)
            start = bisect_right(times, t - window)
            if end - start >= limit:
                t = times[end - limit] + window  # the send that must leave the window first
                moved = True
        if not moved:
            return t


def round_seconds(sends: int, pause: float, limits: Limits) -> int:
    """How long `sends` sends of one account take from scratch: one per `pause`, within the hour / day limits."""
    if sends <= 0:
        return 0
    start = datetime(2000, 1, 1)
    times: list[datetime] = []
    at = start
    for _ in range(sends):
        at = next_slot(times, limits, at)
        times.append(at)
        at += timedelta(seconds=pause)
    return ceil((times[-1] - start).total_seconds() + pause)
