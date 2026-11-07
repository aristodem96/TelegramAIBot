"""How much one run of a campaign asks of its accounts, and whether the schedule leaves them enough time.

Every run gives each sending account `k` sends, and the account may send at most once per pause (the pool enforces it).
So a cycle needs at least `k * pause` seconds; if the schedule starts runs more often, planned sends pile up in a queue
that never empties. Such a schedule is refused when it is saved or started (`SCHEDULE_TOO_DENSE`), and the planner
holds back an account that has fallen behind (`planner.BACKLOG_GRACE`) as a second line of defence.
"""

from dataclasses import dataclass, field
from math import ceil

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountChat, Chat, TgAccount
from app.models.enums import AccountStatus, SenderMode, TargetMode
from app.services.posting.planner import accepts_posts, choose_sender, pause_range, target_allowed


@dataclass
class TargetPlan:
    chat_id: int
    enabled: bool = True
    account_id: int | None = None  # FIXED sender mode


@dataclass
class ScheduleLoad:
    required_seconds: int = 0  # the shortest cycle the busiest account can keep
    sends_per_account: dict[int, int] = field(default_factory=dict)  # sends one run gives each account
    busiest_account_id: int | None = None
    busiest_sends: int = 0
    pause_seconds: float = 0.0  # the longest pause between two sends of the busiest account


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
    for target in enabled:
        chat = chats.get(target.chat_id)
        if chat is None or not target_allowed(target_mode, chat.type) or not accepts_posts(chat):
            continue
        candidates = [
            a
            for a in sorted(usable)
            if (link := links.get((a, target.chat_id))) is not None and link.is_member and not link.is_excluded
        ]
        sender = choose_sender(
            sender_mode, candidates, fixed=target.account_id, allow_fallback=allow_fallback, load=counts
        )
        if sender is not None:
            counts[sender] = counts.get(sender, 0) + 1
    load.sends_per_account = counts
    _, hi = pause_range(pause_min_seconds, pause_max_seconds, idle_activity)
    for account_id, sends in counts.items():
        pause = max(hi, float(accounts[account_id].send_interval_seconds or 0))
        needed = ceil(sends * pause)
        if needed > load.required_seconds:
            load.required_seconds, load.busiest_account_id = needed, account_id
            load.busiest_sends, load.pause_seconds = sends, pause
    return load
