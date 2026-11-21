"""How long one round of a campaign over all its chats takes for its busiest account (shown in the form, ADR-040).

An account sends once per its pace: the campaign's pause, its own interval and 1 h / its hourly limit, whichever is
longest (the limit spreads sends evenly). A round of `k` sends takes about `k * pace`, longer when the daily limit is
reached. Nothing is refused: a run never adds a chat that is still waiting from an earlier run.
"""

from dataclasses import dataclass, field
from math import ceil

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountChat, Chat, TgAccount
from app.models.enums import AccountStatus, ChatType, SenderMode, TargetMode
from app.services.posting import limits
from app.services.posting.planner import accepts_posts, choose_sender, pause_range, target_allowed
from app.services.settings import account_limits


@dataclass
class TargetPlan:
    chat_id: int
    enabled: bool = True
    account_id: int | None = None  # FIXED sender mode
    comments: int = 1  # a channel with a range of posts: comments in one run


@dataclass
class ScheduleLoad:
    required_seconds: int = 0  # the shortest cycle the busiest account can keep
    sends_per_account: dict[int, int] = field(default_factory=dict)  # sends one run gives each account
    busiest_account_id: int | None = None
    busiest_sends: int = 0
    pause_seconds: float = 0.0  # the pace of the busiest account: its pause, or slower when its hourly limit says so
    wanted_seconds: float = 0.0  # the pause the campaign / the account itself asks for (without the hourly limit)
    limit_per_hour: int = 0  # the busiest account's limits for the kind that slows it down most (0 = none)
    limit_per_day: int = 0


async def estimate_load(
    db: AsyncSession,
    user_id: int,
    *,
    account_ids: list[int],
    targets: list[TargetPlan],
    target_mode: TargetMode,
    sender_mode: SenderMode,
    allow_fallback: bool,
    pause_min_seconds: int | None,
    pause_max_seconds: int | None,
    idle_activity: bool,
    every_account: bool = False,
) -> ScheduleLoad:
    """Assigns the targets to accounts the way the planner does (least loaded account that is in the chat) and counts
    the sends per account. Accounts that are only paused for a while still count; dead / disconnected ones do not."""
    load = ScheduleLoad()
    enabled = [t for t in targets if t.enabled]
    if not account_ids or not enabled:
        return load
    accounts = {
        a.id: a
        for a in await db.scalars(select(TgAccount).where(TgAccount.id.in_(account_ids), TgAccount.user_id == user_id))
    }
    usable = {i for i, a in accounts.items() if a.status not in (AccountStatus.DEAD, AccountStatus.DISCONNECTED)}
    chats = {c.id: c for c in await db.scalars(select(Chat).where(Chat.id.in_([t.chat_id for t in enabled])))}
    links = {
        (link.account_id, link.chat_id): link
        for link in await db.scalars(
            select(AccountChat).where(
                AccountChat.account_id.in_(list(usable)), AccountChat.chat_id.in_([t.chat_id for t in enabled])
            )
        )
    }
    counts: dict[int, int] = {}
    per_kind: dict[tuple[int, str], int] = {}
    for target in enabled:
        chat = chats.get(target.chat_id)
        if chat is None or not target_allowed(target_mode, chat.type) or not accepts_posts(chat):
            continue
        candidates = [
            a
            for a in sorted(usable)
            if (link := links.get((a, target.chat_id))) is not None and link.is_member and not link.is_excluded
        ]
        if every_account:  # sender mode ALL: every account writes to all its chats
            senders = candidates
        else:
            sender = choose_sender(
                sender_mode, candidates, fixed=target.account_id, allow_fallback=allow_fallback, load=counts
            )
            senders = [] if sender is None else [sender]
        sends = target.comments if chat.type == ChatType.CHANNEL else 1
        for sender in senders:
            counts[sender] = counts.get(sender, 0) + sends
            key = (sender, limits.kind_of(chat))
            per_kind[key] = per_kind.get(key, 0) + sends
    load.sends_per_account = counts
    _, hi = pause_range(pause_min_seconds, pause_max_seconds, idle_activity)
    defaults = await account_limits(db)  # the owner's values from the admin area (ADR-040)
    for account_id, sends in counts.items():
        account = accounts[account_id]
        kinds = {kind: n for (a, kind), n in per_kind.items() if a == account_id}
        wanted = max(hi, float(account.send_interval_seconds or 0))
        # the kind whose limit slows this account most (messages unless only comments are sent)
        slowest = max(kinds, key=lambda k: (limits.hourly_floor(account, k, defaults), k == limits.MESSAGE))
        pause = max(wanted, limits.hourly_floor(account, slowest, defaults))
        needed = max(
            ceil(sends * pause),
            *(limits.round_seconds(n, pause, limits.limits_for(account, k, defaults)) for k, n in kinds.items()),
        )
        if needed > load.required_seconds:
            own = limits.limits_for(account, slowest, defaults)
            load.required_seconds, load.busiest_account_id = needed, account_id
            load.busiest_sends, load.pause_seconds, load.wanted_seconds = sends, pause, wanted
            load.limit_per_hour, load.limit_per_day = own.per_hour, own.per_day
    return load
