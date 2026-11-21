"""Topic group search: starting a search within the plan, reading its candidates, and building a collection from the
chosen groups (ADR-042). The Telegram work is in `services/telegram/discovery.py` and `folder_build.py`."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tg_limits import folder_capacity
from app.models import (
    AccountChat,
    AccountFolder,
    Chat,
    DiscoveryCandidate,
    DiscoverySearch,
    GroupCollection,
    JoinTask,
    TgAccount,
    User,
)
from app.models.enums import (
    AccountStatus,
    CollectionStatus,
    DiscoveryMode,
    DiscoveryStatus,
    JoinTaskStatus,
    LimitKind,
    UserRole,
)
from app.services.billing import limits, usage
from app.services.billing.subscription import get_entitlement
from app.services.errors import ServiceError
from app.services.telegram.joiner import JoinTaskError, create_join_task

FLOOD_KEY = "discovery:flood:{account_id}"
STALE_SEARCH = timedelta(hours=1)  # a search that ran longer is dead (the worker timeout is 30 minutes)
MAX_CHOSEN = 300
STALE_BUILD = timedelta(minutes=20)  # a folder step that long in "building" did not finish


class SearchBusy(ServiceError):
    """The account is searching already: one search at a time protects it."""

    code = "SEARCH_RUNNING"
    kind = "conflict"


class SearchCooldown(ServiceError):
    """Telegram asked this account to wait; searching with it resumes after that."""

    code = "SEARCH_COOLDOWN"
    kind = "conflict"


class DiscoveryInputError(ServiceError):
    code = "DISCOVERY_INPUT"
    kind = "invalid"


async def _is_staff(db: AsyncSession, user_id: int) -> bool:
    """Admins and the owner search for the catalog (9.31e): the plan limits of searches are not theirs."""
    role = await db.scalar(select(User.role).where(User.id == user_id))
    return role in (UserRole.ADMIN, UserRole.OWNER)


async def search_limits(db: AsyncSession, user_id: int) -> tuple[int | None, int, int | None]:
    """(searches a day allowed, used in the last 24 h, groups in a result) for the user's plan. Unlimited = None."""
    used = await usage.count_searches(db, user_id)
    if not limits.enforced() or await _is_staff(db, user_id):
        return None, used, None
    ent = await get_entitlement(db, user_id)
    return ent.limit(LimitKind.SEARCHES_PER_DAY), used, ent.search_results


async def cooldown_seconds(redis: Any, account_id: int) -> int:
    ttl = await redis.ttl(FLOOD_KEY.format(account_id=account_id))
    return max(int(ttl), 0) if ttl is not None else 0


async def start_search(
    db: AsyncSession,
    redis: Any,
    user_id: int,
    account: TgAccount,
    topic: str,
    min_members: int = 0,
    fresh: bool = False,
    mode: DiscoveryMode = DiscoveryMode.PRECISE,
    *,
    kind: str = "chats",
) -> DiscoverySearch:
    """Check the plan, the account and the cooldown; record the search (the caller queues the job and commits)."""
    topic = " ".join(topic.split())
    if len(topic) < 2:
        raise DiscoveryInputError("The topic is too short")
    if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        raise DiscoveryInputError("The account is not connected", code="ACCOUNT_NOT_ACTIVE", kind="conflict")
    if not await _is_staff(db, user_id):
        await limits.check_limit(db, user_id, LimitKind.SEARCHES_PER_DAY)
    wait = await cooldown_seconds(redis, account.id)
    if wait:
        raise SearchCooldown("Telegram asked this account to wait", params={"seconds": wait})
    busy = await db.scalar(
        select(func.count())
        .select_from(DiscoverySearch)
        .where(
            DiscoverySearch.account_id == account.id,
            DiscoverySearch.status.in_([DiscoveryStatus.QUEUED, DiscoveryStatus.RUNNING]),
            DiscoverySearch.created_at >= datetime.now(UTC) - STALE_SEARCH,
        )
    )
    if busy:
        raise SearchBusy("This account is searching already")
    _, _, results = await search_limits(db, user_id)
    search = DiscoverySearch(
        user_id=user_id,
        account_id=account.id,
        topic=topic[:200],
        min_members=max(min_members, 0),
        use_cache=not fresh,
        mode=mode,
        kind=kind if kind in ("chats", "channels") else "chats",
        results_limit=results,
    )
    db.add(search)
    await db.flush()
    return search


async def accounts_in(db: AsyncSession, user_id: int, tg_chat_ids: list[int]) -> dict[int, tuple[int, int]]:
    """tg_chat_id -> (accounts of the user that are in the chat, accounts of the user)."""
    total = await db.scalar(select(func.count()).select_from(TgAccount).where(TgAccount.user_id == user_id)) or 0
    if not tg_chat_ids:
        return {}
    rows = await db.execute(
        select(Chat.tg_chat_id, func.count())
        .join(AccountChat, AccountChat.chat_id == Chat.id)
        .join(TgAccount, TgAccount.id == AccountChat.account_id)
        .where(TgAccount.user_id == user_id, AccountChat.is_member.is_(True), Chat.tg_chat_id.in_(tg_chat_ids))
        .group_by(Chat.tg_chat_id)
    )
    have = dict(rows.all())
    return {t: (have.get(t, 0), total) for t in tg_chat_ids}


# ---- collections ----


async def _target_folder(
    db: AsyncSession, lead: TgAccount, chosen: list[DiscoveryCandidate], folder_id: int
) -> AccountFolder:
    """The existing folder the groups go to: a folder of the lead account with room for them. The room is judged by
    what the service knows of the folder; the worker looks again at the live folder and adds as many as fit."""
    folder = await db.get(AccountFolder, folder_id)
    if folder is None or folder.account_id != lead.id:
        raise DiscoveryInputError(
            "The folder is not a folder of the first account", code="FOLDER_NOT_FOUND", kind="not_found"
        )
    inside = set(
        await db.scalars(
            select(Chat.tg_chat_id).where(
                Chat.id.in_(folder.chat_ids or [0]), Chat.tg_chat_id.in_([c.tg_chat_id for c in chosen])
            )
        )
    )
    new = len([c for c in chosen if c.tg_chat_id not in inside])
    free = folder_capacity(bool(lead.is_premium)) - len(folder.chat_ids or [])
    if new and free <= 0:
        raise DiscoveryInputError("The folder is full", code="FOLDER_FULL", kind="conflict")
    if new > free:
        raise DiscoveryInputError(
            f"The folder has room for {free} more groups", code="FOLDER_NOT_ENOUGH_SPACE", kind="conflict",
            params={"free": free, "chosen": new},
        )  # fmt: skip
    return folder


def _collection_entry(c: DiscoveryCandidate) -> dict[str, Any]:
    """What the collection keeps of a chosen result. A channel, and the comments group of a public channel found by a
    chat search, are kept as the channel (ADR-062): joining it by @username also joins its discussion group, and the
    channel is the target of a campaign with comments under the posts."""
    if c.is_channel:
        return {"tg_chat_id": c.tg_chat_id, "username": c.username, "title": c.title, "channel": True}
    if c.channel_username and c.channel_tg_id:
        return {"tg_chat_id": c.channel_tg_id, "username": c.channel_username, "title": c.channel_title or c.title,
                "channel": True}  # fmt: skip
    return {"tg_chat_id": c.tg_chat_id, "username": c.username, "title": c.title}


async def create_collection(
    db: AsyncSession,
    user_id: int,
    search: DiscoverySearch,
    candidate_ids: list[int],
    account_ids: list[int],
    title: str | None,
    folder_id: int | None = None,
) -> GroupCollection:
    """Chosen groups -> a collection; the first account joins them (the others later join by the folders' links).
    Commits nothing: the caller does."""
    if search.status != DiscoveryStatus.DONE:
        raise DiscoveryInputError("The search is not finished", code="SEARCH_NOT_DONE", kind="conflict")
    ids = list(dict.fromkeys(candidate_ids))
    if not ids or len(ids) > MAX_CHOSEN:
        raise DiscoveryInputError(f"Choose from 1 to {MAX_CHOSEN} groups")
    chosen = list(
        await db.scalars(
            select(DiscoveryCandidate).where(DiscoveryCandidate.search_id == search.id, DiscoveryCandidate.id.in_(ids))
        )
    )
    if len(chosen) != len(ids):
        raise DiscoveryInputError("Some groups are not in this search", code="CANDIDATE_NOT_FOUND", kind="not_found")
    order = {cid: i for i, cid in enumerate(ids)}
    chosen.sort(key=lambda c: order[c.id])
    account_ids = list(dict.fromkeys(account_ids))
    accounts = {
        a.id: a
        for a in await db.scalars(select(TgAccount).where(TgAccount.id.in_(account_ids), TgAccount.user_id == user_id))
    }
    if not account_ids or set(account_ids) - set(accounts):
        raise DiscoveryInputError("Accounts not found", code="ACCOUNT_NOT_FOUND", kind="not_found")
    for a in accounts.values():
        if a.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
            raise DiscoveryInputError("An account is not connected", code="ACCOUNT_NOT_ACTIVE", kind="conflict")
    lead = account_ids[0]
    folder = await _target_folder(db, accounts[lead], chosen, folder_id) if folder_id is not None else None

    collection = GroupCollection(
        user_id=user_id,
        search_id=search.id,
        title=(title or "").strip()[:128],
        topic=search.topic,
        language=search.language,
        lead_account_id=lead,
        target_folder_id=folder.id if folder else None,
        account_ids=account_ids,
        chats=list({e["tg_chat_id"]: e for e in map(_collection_entry, chosen)}.values()),  # a channel once
    )
    already = set(
        await db.scalars(
            select(Chat.tg_chat_id)
            .join(AccountChat, AccountChat.chat_id == Chat.id)
            .where(
                AccountChat.account_id == lead,
                AccountChat.is_member.is_(True),
                Chat.tg_chat_id.in_([e["tg_chat_id"] for e in collection.chats]),
            )
        )
    )
    entries = collection.chats
    todo = [e for e in entries if e["tg_chat_id"] not in already]
    if todo:
        try:
            task = await create_join_task(db, user_id, [lead], [f"@{e['username']}" for e in todo])
        except JoinTaskError as exc:
            raise DiscoveryInputError(str(exc), code="JOIN_REJECTED") from exc
        collection.join_task_id = task.id
    db.add(collection)
    await db.flush()
    return collection


async def collections_due(db: AsyncSession, now: datetime | None = None) -> list[GroupCollection]:
    """Collections whose joining (or sharing) task has finished: the next step can run. A step that died half way
    (status "building" for long) is run again."""
    now = now or datetime.now(UTC)
    done = (JoinTaskStatus.DONE, JoinTaskStatus.CANCELLED)
    joining = await db.scalars(
        select(GroupCollection)
        .outerjoin(JoinTask, JoinTask.id == GroupCollection.join_task_id)
        .where(
            GroupCollection.status == CollectionStatus.JOINING,
            (GroupCollection.join_task_id.is_(None)) | (JoinTask.status.in_(done)),
        )
    )
    stuck = await db.scalars(
        select(GroupCollection).where(
            GroupCollection.status == CollectionStatus.BUILDING, GroupCollection.updated_at < now - STALE_BUILD
        )
    )
    sharing = await db.scalars(
        select(GroupCollection)
        .join(JoinTask, JoinTask.id == GroupCollection.share_task_id)
        .where(GroupCollection.status == CollectionStatus.SHARING, JoinTask.status.in_(done))
    )
    return [*joining, *stuck, *sharing]
