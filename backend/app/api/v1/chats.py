import random
import time
from collections import defaultdict
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.api.deps import CurrentUser, Db, Paging, RedisDep
from app.api.errors import ApiError, NotFound
from app.api.naming import account_name
from app.api.queue import Queue, get_queue
from app.core.config import get_settings
from app.models import AccountChat, AccountFolder, Chat, TgAccount
from app.models.enums import AccountStatus, ChatType
from app.schemas.chats import (
    ActivityCheckIn,
    ActivityCheckOut,
    ChatAccountOut,
    ChatActionRequest,
    ChatActionResult,
    ChatActionSkipped,
    ChatGroupOut,
    ChatLinkOut,
    ChatRef,
    FolderChatOut,
    FolderLeaveRequest,
    FolderLeaveResult,
    FolderLeaveSkipped,
    FolderOut,
    FolderRef,
    FolderShareResult,
)
from app.schemas.common import Page
from app.schemas.jobs import JobRef
from app.services.analytics.problems import close_chat_problems
from app.services.posting.exclusions import exclude_chats, include_chats
from app.services.telegram import chat_activity
from app.services.telegram.rights import can_send_text

router = APIRouter(prefix="/chats", tags=["chats"])

FOLDER_DELETE_MARGIN_SECONDS = 20  # a regular folder is deleted after its groups were left
LEAVE_PAUSE = (30, 70)  # seconds between two groups left by one account, random so the pace is not mechanical:
# leaving many groups in a burst invites FloodWait and looks like abuse to Telegram (owner 2026-11-14)
LARGE_FOLDER = 5  # a shared folder with more groups than this is not left in one request but group by group


def _can_write(chat: Chat, link: AccountChat) -> bool | None:
    return can_send_text(chat.type, link.rights)


def _out(link: AccountChat, chat: Chat, account: TgAccount, folders: list[FolderRef], threshold: int) -> ChatLinkOut:
    return ChatLinkOut(
        account_id=account.id,
        account_name=account_name(account),
        chat_id=chat.id,
        tg_chat_id=chat.tg_chat_id,
        type=chat.type,
        title=chat.title,
        username=chat.username,
        members_count=chat.members_count,
        slowmode_seconds=chat.slowmode_seconds,
        has_comments=chat.type == ChatType.CHANNEL and bool(chat.linked_chat_id),
        is_member=link.is_member,
        is_admin=link.is_admin,
        can_write=_can_write(chat, link),
        rights=link.rights,
        is_excluded=link.is_excluded,
        excluded_reason=link.excluded_reason,
        excluded_at=link.excluded_at,
        consecutive_errors=link.consecutive_errors or 0,
        write_forbidden_errors=link.write_forbidden_errors or 0,
        is_problem=link.is_member and not link.is_excluded and (link.consecutive_errors or 0) >= threshold,
        last_success_at=link.last_success_at,
        last_error_at=link.last_error_at,
        folders=folders,
    )


async def _link_filters(
    db: Db,
    user: CurrentUser,
    account_id: list[int] | None,
    type: list[ChatType] | None,
    folder_id: int | None,
    state: str | None,
    can_write: bool | None,
    q: str | None,
    threshold: int,
) -> list:  # type: ignore[type-arg]
    """Conditions on (account, chat) rows shared by the list per account and the list per chat."""
    where = [TgAccount.user_id == user.id]
    if account_id:
        where.append(TgAccount.id.in_(account_id))
    if type:
        where.append(Chat.type.in_(type))
    if state == "left":
        where.append(AccountChat.is_member.is_(False))
    else:
        where.append(AccountChat.is_member.is_(True))
        if state == "active":
            where.append(AccountChat.is_excluded.is_(False))
        elif state == "excluded":
            where.append(AccountChat.is_excluded.is_(True))
        elif state == "problem":
            where += [AccountChat.is_excluded.is_(False), AccountChat.consecutive_errors >= threshold]
    if can_write is not None:
        flag = AccountChat.rights["send_text"].as_boolean()
        where += [Chat.type != ChatType.CHANNEL, flag.is_(can_write)]
    if q and q.strip():
        needle = q.strip().lower()
        where.append(
            func.lower(Chat.title).contains(needle, autoescape=True)
            | func.lower(func.coalesce(Chat.username, "")).contains(needle, autoescape=True)
        )
    if folder_id is not None:
        folder = await db.scalar(
            select(AccountFolder)
            .join(TgAccount, TgAccount.id == AccountFolder.account_id)
            .where(AccountFolder.id == folder_id, TgAccount.user_id == user.id)
        )
        # An unknown folder shows nothing (not an error: the filter just matches no chat).
        where += [AccountChat.account_id == (folder.account_id if folder else -1)]
        where.append(Chat.id.in_(folder.chat_ids if folder else []))

    return where


@router.get("")
async def list_chats(
    user: CurrentUser,
    db: Db,
    paging: Paging,
    account_id: Annotated[list[int] | None, Query()] = None,
    type: Annotated[list[ChatType] | None, Query()] = None,
    folder_id: Annotated[int | None, Query(description="Only chats of this folder (of one account)")] = None,
    state: Annotated[
        str | None,
        Query(
            pattern="^(active|excluded|problem|left)$",
            description="active = in the sending pool, excluded = member but excluded, problem = errors in a row, "
            "left = no longer a member. Without it: every chat the account is a member of.",
        ),
    ] = None,
    can_write: Annotated[bool | None, Query(description="Text allowed / forbidden (channels are left out)")] = None,
    q: Annotated[str | None, Query(max_length=64, description="Search in title and @username")] = None,
) -> Page[ChatLinkOut]:
    """Chats of the user's accounts, one row per (account, chat), with rights, folders and sending-pool state."""
    threshold = get_settings().exclusion_suggest_threshold
    where = await _link_filters(db, user, account_id, type, folder_id, state, can_write, q, threshold)

    base = (
        select(AccountChat, Chat, TgAccount)
        .join(Chat, Chat.id == AccountChat.chat_id)
        .join(TgAccount, TgAccount.id == AccountChat.account_id)
        .where(*where)
    )
    total = (
        await db.scalar(
            select(func.count())
            .select_from(AccountChat)
            .join(Chat, Chat.id == AccountChat.chat_id)
            .join(TgAccount, TgAccount.id == AccountChat.account_id)
            .where(*where)
        )
        or 0
    )
    rows = (
        await db.execute(
            base.order_by(func.lower(Chat.title), AccountChat.account_id, AccountChat.id)
            .limit(paging.limit)
            .offset(paging.offset)
        )
    ).all()

    by_account: dict[int, list[AccountFolder]] = defaultdict(list)
    account_ids = {account.id for _, _, account in rows}
    if account_ids:
        for folder in await db.scalars(
            select(AccountFolder).where(AccountFolder.account_id.in_(account_ids)).order_by(AccountFolder.id)
        ):
            by_account[folder.account_id].append(folder)
    items = [
        _out(
            link,
            chat,
            account,
            [FolderRef(id=f.id, title=f.title) for f in by_account[account.id] if chat.id in (f.chat_ids or [])],
            threshold,
        )
        for link, chat, account in rows
    ]
    return Page[ChatLinkOut](items=items, total=total, limit=paging.limit, offset=paging.offset)


ActivityFilter = Annotated[
    str | None,
    Query(pattern="^(alive|quiet|dead|unchecked)$", description="By the last activity check and the thresholds below"),
]


def _activity_filter(activity: str | None, alive_from: int, min_members: int) -> list:  # type: ignore[type-arg]
    """dead = no messages in a day or fewer members than `min_members`; quiet = fewer than `alive_from` messages;
    alive = at least `alive_from` messages and `min_members` members; unchecked = never measured."""
    checked = Chat.activity_checked_at.is_not(None)
    enough = func.coalesce(Chat.members_count, 0) >= min_members
    if activity == "unchecked":
        return [Chat.activity_checked_at.is_(None)]
    if activity == "dead":
        return [checked, (Chat.messages_24h == 0) | ~enough]
    if activity == "quiet":
        return [checked, enough, Chat.messages_24h > 0, Chat.messages_24h < alive_from]
    if activity == "alive":
        return [checked, enough, Chat.messages_24h >= alive_from]
    return []


@router.get("/grouped")
async def list_chats_grouped(
    user: CurrentUser,
    db: Db,
    paging: Paging,
    account_id: Annotated[list[int] | None, Query()] = None,
    type: Annotated[list[ChatType] | None, Query()] = None,
    folder_id: Annotated[int | None, Query()] = None,
    state: Annotated[str | None, Query(pattern="^(active|excluded|problem|left)$")] = None,
    can_write: Annotated[bool | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=64)] = None,
    activity: ActivityFilter = None,
    alive_from: Annotated[int, Query(ge=1, le=100_000, description="Messages a day from which a chat is alive")] = 10,
    min_members: Annotated[int, Query(ge=0, le=10_000_000, description="Fewer members = dead")] = 0,
) -> Page[ChatGroupOut]:
    """One row per chat with the user's accounts in it (the same filters as the list per account) and its activity."""
    threshold = get_settings().exclusion_suggest_threshold
    where = await _link_filters(db, user, account_id, type, folder_id, state, can_write, q, threshold)
    where += _activity_filter(activity, alive_from, min_members)
    joined = (
        select(Chat.id)
        .select_from(AccountChat)
        .join(Chat, Chat.id == AccountChat.chat_id)
        .join(TgAccount, TgAccount.id == AccountChat.account_id)
        .where(*where)
        .distinct()
    )
    total = await db.scalar(select(func.count()).select_from(joined.subquery())) or 0
    chat_ids = list(
        await db.scalars(
            select(Chat.id)
            .where(Chat.id.in_(joined))
            .order_by(func.lower(Chat.title), Chat.id)
            .limit(paging.limit)
            .offset(paging.offset)
        )
    )
    rows = (
        await db.execute(
            select(AccountChat, Chat, TgAccount)
            .join(Chat, Chat.id == AccountChat.chat_id)
            .join(TgAccount, TgAccount.id == AccountChat.account_id)
            .where(*where, Chat.id.in_(chat_ids))
            .order_by(AccountChat.account_id)
        )
    ).all() if chat_ids else []  # fmt: skip
    by_account: dict[int, list[AccountFolder]] = defaultdict(list)
    account_ids = {account.id for _, _, account in rows}
    if account_ids:
        for folder in await db.scalars(
            select(AccountFolder).where(AccountFolder.account_id.in_(account_ids)).order_by(AccountFolder.id)
        ):
            by_account[folder.account_id].append(folder)
    chats: dict[int, Chat] = {}
    accounts: dict[int, list[ChatAccountOut]] = defaultdict(list)
    for link, chat, account in rows:
        chats[chat.id] = chat
        accounts[chat.id].append(
            ChatAccountOut(
                account_id=account.id,
                account_name=account_name(account),
                is_member=link.is_member,
                is_admin=link.is_admin,
                can_write=_can_write(chat, link),
                is_excluded=link.is_excluded,
                excluded_reason=link.excluded_reason,
                consecutive_errors=link.consecutive_errors or 0,
                write_forbidden_errors=link.write_forbidden_errors or 0,
                is_problem=link.is_member and not link.is_excluded and (link.consecutive_errors or 0) >= threshold,
                last_success_at=link.last_success_at,
                folders=[
                    FolderRef(id=f.id, title=f.title) for f in by_account[account.id] if chat.id in (f.chat_ids or [])
                ],
            )
        )
    items = [
        ChatGroupOut(
            chat_id=c.id,
            tg_chat_id=c.tg_chat_id,
            type=c.type,
            title=c.title,
            username=c.username,
            members_count=c.members_count,
            slowmode_seconds=c.slowmode_seconds,
            has_comments=c.type == ChatType.CHANNEL and bool(c.linked_chat_id),
            messages_24h=c.messages_24h,
            activity_checked_at=c.activity_checked_at,
            accounts=accounts[c.id],
        )
        for c in (chats[i] for i in chat_ids if i in chats)
    ]
    return Page[ChatGroupOut](items=items, total=total, limit=paging.limit, offset=paging.offset)


def _check_out(state: chat_activity.CheckState) -> ActivityCheckOut:
    return ActivityCheckOut(id=state.id, total=state.total, done=state.done, failed=state.failed,
                            missing=state.missing, errors=state.errors, finished=state.finished)  # fmt: skip


@router.post("/activity-check", status_code=201)
async def start_activity_check(
    body: ActivityCheckIn, user: CurrentUser, db: Db, redis: RedisDep, queue: Annotated[Queue, Depends(get_queue)]
) -> ActivityCheckOut:
    """Measure members and messages of the last 24 hours of the chosen chats (ADR-039). Each chat is measured by a
    working account of the user that is in it; the numbers land on the chats, the progress is polled."""
    state = await chat_activity.plan_check(db, user.id, body.chat_ids)
    store = chat_activity.CheckStore(redis)
    await store.save(state)
    if state.pairs:
        await queue.enqueue("chat_activity_check", state.id, account=None, job_id=f"chat_activity:{state.id}")
    return _check_out(state)


@router.get("/activity-check/{check_id}")
async def get_activity_check(check_id: str, user: CurrentUser, redis: RedisDep) -> ActivityCheckOut:
    state = await chat_activity.CheckStore(redis).get(check_id)
    if state is None or state.user_id != user.id:
        raise NotFound("Activity check")
    return _check_out(state)


@router.get("/folders")
async def list_folders(
    user: CurrentUser, db: Db, account_id: Annotated[list[int] | None, Query()] = None
) -> list[FolderOut]:
    """Telegram folders of the user's accounts, with their chats (the folder filter and the "Folders" tab)."""
    stmt = (
        select(AccountFolder, TgAccount)
        .join(TgAccount, TgAccount.id == AccountFolder.account_id)
        .where(TgAccount.user_id == user.id)
        .order_by(AccountFolder.account_id, AccountFolder.id)
    )
    if account_id:
        stmt = stmt.where(AccountFolder.account_id.in_(account_id))
    folders = list(await db.execute(stmt))
    chat_ids = {cid for folder, _ in folders for cid in folder.chat_ids or []}
    chats = {c.id: c for c in await db.scalars(select(Chat).where(Chat.id.in_(chat_ids)))} if chat_ids else {}
    member = {
        (a, c): m
        for a, c, m in await db.execute(
            select(AccountChat.account_id, AccountChat.chat_id, AccountChat.is_member).where(
                AccountChat.account_id.in_({f.account_id for f, _ in folders}), AccountChat.chat_id.in_(chat_ids)
            )
        )
    }
    # A shared folder is the same on every account that has it: matched by the title among the user's accounts.
    by_title: dict[str, set[int]] = defaultdict(set)
    for title, account_id in await db.execute(
        select(AccountFolder.title, AccountFolder.account_id)
        .join(TgAccount, TgAccount.id == AccountFolder.account_id)
        .where(TgAccount.user_id == user.id, AccountFolder.is_chatlist.is_(True))
    ):
        by_title[title].add(account_id)
    out = []
    for f, account in folders:
        items = [
            FolderChatOut(
                chat_id=cid,
                title=chats[cid].title,
                type=chats[cid].type,
                is_member=member.get((f.account_id, cid), False),
            )
            for cid in f.chat_ids or []
            if cid in chats
        ]
        out.append(
            FolderOut(
                id=f.id,
                account_id=f.account_id,
                account_name=account_name(account),
                title=f.title,
                emoticon=f.emoticon,
                is_chatlist=f.is_chatlist,
                invite_links=f.invite_links or [],
                shared_accounts=len(by_title.get(f.title, set()) - {f.account_id}) if f.invite_links else 0,
                chats_count=len(items),
                members_count=sum(i.is_member for i in items),
                chats=sorted(items, key=lambda i: i.title.lower()),
                synced_at=f.synced_at,
            )
        )
    return out


@router.post("/folders/leave")
async def leave_folders(
    body: FolderLeaveRequest, user: CurrentUser, db: Db, queue: Annotated[Queue, Depends(get_queue)]
) -> FolderLeaveResult:
    """Leave folders of the user's accounts (ADR-041): the folder and, by choice, its groups. Runs in the background."""
    folder_ids = list(dict.fromkeys(body.folder_ids))
    rows = await db.execute(
        select(AccountFolder, TgAccount)
        .join(TgAccount, TgAccount.id == AccountFolder.account_id)
        .where(TgAccount.user_id == user.id, AccountFolder.id.in_(folder_ids))
    )
    known = {f.id: (f, a) for f, a in rows}
    result = FolderLeaveResult(done=[], skipped=[])
    minute = int(time.time() // 60)
    waited: dict[int, float] = defaultdict(float)  # per account: seconds until its next group may be left
    for folder_id in folder_ids:
        entry = known.get(folder_id)
        if entry is None:
            result.skipped.append(FolderLeaveSkipped(folder_id=folder_id, code="NOT_FOUND"))
            continue
        folder, account = entry
        if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
            result.skipped.append(FolderLeaveSkipped(folder_id=folder_id, code="ACCOUNT_NOT_ACTIVE"))
            continue
        members: list[int] = []
        if body.leave_chats:
            members = list(
                await db.scalars(
                    select(AccountChat.chat_id).where(
                        AccountChat.account_id == account.id,
                        AccountChat.is_member.is_(True),
                        AccountChat.chat_id.in_(folder.chat_ids or []),
                    )
                )
            )
        # A regular folder has no "leave with groups" request, and a big shared one would leave everything in one
        # burst: the groups go one by one with pauses, then the folder is removed.
        one_by_one = bool(members) and (not folder.is_chatlist or len(members) > LARGE_FOLDER)
        if one_by_one:
            for chat_id in members:
                job_id = await queue.enqueue(
                    "leave_chat",
                    account.id,
                    chat_id,
                    "folder",
                    account=account.id,
                    job_id=f"leave:{account.id}:{chat_id}:folder:{minute}",
                    defer_by=waited[account.id] or None,
                )
                waited[account.id] += random.uniform(*LEAVE_PAUSE)
                await queue.track(user.id, job_id)
                result.jobs.append(JobRef(id=chat_id, job_id=job_id or ""))
        delay = waited[account.id] + FOLDER_DELETE_MARGIN_SECONDS if one_by_one else 0
        job_id = await queue.enqueue(
            "leave_folder",
            account.id,
            folder.id,
            body.leave_chats and not (one_by_one and folder.is_chatlist),  # the groups are gone already
            account=account.id,
            job_id=f"leave_folder:{folder.id}:{minute}",
            defer_by=delay or None,
        )
        await queue.track(user.id, job_id)
        result.jobs.append(JobRef(id=folder.id, job_id=job_id or ""))
        result.done.append(folder.id)
    return result


@router.post("/folders/{folder_id}/link")
async def create_folder_link(
    folder_id: int, user: CurrentUser, db: Db, queue: Annotated[Queue, Depends(get_queue)]
) -> JobRef:
    """Make a share link (t.me/addlist/...) of the folder: its account does it in Telegram, in the background. Follow
    the job with `GET /jobs`; the folder list then has the link. 409 `ACCOUNT_NOT_ACTIVE`."""
    row = (
        await db.execute(
            select(AccountFolder, TgAccount)
            .join(TgAccount, TgAccount.id == AccountFolder.account_id)
            .where(AccountFolder.id == folder_id, TgAccount.user_id == user.id)
        )
    ).first()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "Folder not found")
    folder, account = row
    if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        raise ApiError(409, "ACCOUNT_NOT_ACTIVE", "The account is not connected")
    job_id = await queue.enqueue(
        "folder_link", account.id, folder.id, account=account.id, job_id=f"folder_link:{folder.id}:{int(time.time())}"
    )
    await queue.track(user.id, job_id)
    return JobRef(id=folder.id, job_id=job_id or "")


SHARE_PULL_FIRST = 60  # seconds: the owner refreshes the links first
SHARE_PULL_GAP = 45  # between two accounts joining the new chats


@router.post("/folders/{folder_id}/share-update")
async def update_shared_folder(
    folder_id: int, user: CurrentUser, db: Db, queue: Annotated[Queue, Depends(get_queue)]
) -> FolderShareResult:
    """Chats added to a shared folder reach the other accounts: the owner (the account that made the link) puts every
    chat of the folder into its links, then each other account with the folder joins the new ones (Telegram never does
    it by itself). 409 `NO_FOLDER_LINK` for a folder without a link of this account."""
    row = (
        await db.execute(
            select(AccountFolder, TgAccount)
            .join(TgAccount, TgAccount.id == AccountFolder.account_id)
            .where(AccountFolder.id == folder_id, TgAccount.user_id == user.id)
        )
    ).first()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "Folder not found")
    folder, owner = row
    if not folder.invite_links:
        raise ApiError(409, "NO_FOLDER_LINK", "This account has no link of the folder")
    if owner.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        raise ApiError(409, "ACCOUNT_NOT_ACTIVE", "The account is not connected")
    others = list(
        await db.execute(
            select(AccountFolder)
            .join(TgAccount, TgAccount.id == AccountFolder.account_id)
            .where(
                TgAccount.user_id == user.id,
                TgAccount.id != owner.id,
                TgAccount.status.not_in([AccountStatus.DEAD, AccountStatus.DISCONNECTED]),
                AccountFolder.is_chatlist.is_(True),
                AccountFolder.title == folder.title,
            )
            .order_by(AccountFolder.account_id)
        )
    )
    stamp = int(time.time())
    result = FolderShareResult(accounts=len(others))
    job_id = await queue.enqueue(
        "folder_share_owner", owner.id, folder.id, account=owner.id, job_id=f"folder_share:{folder.id}:{stamp}"
    )
    await queue.track(user.id, job_id)
    result.jobs.append(JobRef(id=folder.id, job_id=job_id or ""))
    for i, (other,) in enumerate(others):
        job_id = await queue.enqueue(
            "folder_share_pull",
            other.account_id,
            other.id,
            account=other.account_id,
            job_id=f"folder_pull:{other.id}:{stamp}",
            defer_by=SHARE_PULL_FIRST + i * SHARE_PULL_GAP,
        )
        await queue.track(user.id, job_id)
        result.jobs.append(JobRef(id=other.id, job_id=job_id or ""))
    return result


@router.post("/actions")
async def run_chat_action(
    body: ChatActionRequest, user: CurrentUser, db: Db, queue: Annotated[Queue, Depends(get_queue)]
) -> ChatActionResult:
    """Exclude from sending / return to the pool / leave the group, for one or many (account, chat) pairs.
    Pairs that cannot take it are listed in `skipped`; leaving runs in the background, spaced out per account."""
    pairs = list(dict.fromkeys((i.account_id, i.chat_id) for i in body.items))
    rows = await db.execute(
        select(AccountChat, TgAccount)
        .join(TgAccount, TgAccount.id == AccountChat.account_id)
        .where(TgAccount.user_id == user.id, AccountChat.account_id.in_({a for a, _ in pairs}))
    )
    known = {(link.account_id, link.chat_id): (link, account) for link, account in rows}

    result = ChatActionResult(done=[], skipped=[])
    valid: list[tuple[int, int]] = []
    for account_id, chat_id in pairs:
        entry = known.get((account_id, chat_id))
        if entry is None:
            result.skipped.append(ChatActionSkipped(account_id=account_id, chat_id=chat_id, code="NOT_FOUND"))
            continue
        link, account = entry
        code = None
        if not link.is_member:
            code = "NOT_MEMBER"  # left already: excluding / returning it makes no sense
        elif body.action == "leave" and account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
            code = "ACCOUNT_NOT_ACTIVE"
        if code:
            result.skipped.append(ChatActionSkipped(account_id=account_id, chat_id=chat_id, code=code))
        else:
            valid.append((account_id, chat_id))

    if body.action == "leave":
        minute = int(time.time() // 60)
        waited = defaultdict(float)
        for account_id, chat_id in valid:
            job_id = await queue.enqueue(
                "leave_chat",
                account_id,
                chat_id,
                "manual",
                account=account_id,
                job_id=f"leave:{account_id}:{chat_id}:manual:{minute}",
                defer_by=waited[account_id] or None,
            )
            waited[account_id] += random.uniform(*LEAVE_PAUSE)
            await queue.track(user.id, job_id)
            result.jobs.append(JobRef(id=chat_id, job_id=job_id or ""))
    elif body.action == "exclude":
        await exclude_chats(db, user.id, valid, body.reason.strip() if body.reason and body.reason.strip() else None)
        await close_chat_problems(db, valid, "excluded")  # not 5 minutes later, at the next reconciliation
        await db.commit()
    else:
        await include_chats(db, user.id, valid)
        await db.commit()
    result.done = [ChatRef(account_id=a, chat_id=c) for a, c in valid]
    return result
