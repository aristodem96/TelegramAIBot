import time
from collections import defaultdict
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.api.deps import CurrentUser, Db, Paging
from app.api.queue import Queue, get_queue
from app.core.config import get_settings
from app.models import AccountChat, AccountFolder, Chat, TgAccount
from app.models.enums import AccountStatus, ChatType
from app.schemas.chats import (
    ChatActionRequest,
    ChatActionResult,
    ChatActionSkipped,
    ChatLinkOut,
    ChatRef,
    FolderOut,
    FolderRef,
)
from app.schemas.common import Page
from app.services.posting.exclusions import exclude_chats, include_chats

router = APIRouter(prefix="/chats", tags=["chats"])

LEAVE_STAGGER_SECONDS = 8  # between two groups left by one account: leaving in a burst invites FloodWait


def _account_name(a: TgAccount) -> str:
    return a.first_name or (f"@{a.username}" if a.username else a.phone) or f"#{a.id}"


def _can_write(chat: Chat, link: AccountChat) -> bool | None:
    if chat.type == ChatType.CHANNEL or not link.rights:
        return None
    value = link.rights.get("send_text")
    return None if value is None else bool(value)


def _out(link: AccountChat, chat: Chat, account: TgAccount, folders: list[FolderRef], threshold: int) -> ChatLinkOut:
    return ChatLinkOut(
        account_id=account.id,
        account_name=_account_name(account),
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


@router.get("/folders")
async def list_folders(
    user: CurrentUser, db: Db, account_id: Annotated[list[int] | None, Query()] = None
) -> list[FolderOut]:
    """Telegram folders of the user's accounts (for the folder filter)."""
    stmt = (
        select(AccountFolder)
        .join(TgAccount, TgAccount.id == AccountFolder.account_id)
        .where(TgAccount.user_id == user.id)
        .order_by(AccountFolder.account_id, AccountFolder.id)
    )
    if account_id:
        stmt = stmt.where(AccountFolder.account_id.in_(account_id))
    return [
        FolderOut(
            id=f.id,
            account_id=f.account_id,
            title=f.title,
            emoticon=f.emoticon,
            is_chatlist=f.is_chatlist,
            chats_count=len(f.chat_ids or []),
            synced_at=f.synced_at,
        )
        for f in await db.scalars(stmt)
    ]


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
        position: dict[int, int] = defaultdict(int)
        for account_id, chat_id in valid:
            await queue.enqueue(
                "leave_chat",
                account_id,
                chat_id,
                "manual",
                job_id=f"leave:{account_id}:{chat_id}:manual:{minute}",
                defer_by=position[account_id] * LEAVE_STAGGER_SECONDS or None,
            )
            position[account_id] += 1
    elif body.action == "exclude":
        await exclude_chats(db, user.id, valid, body.reason.strip() if body.reason and body.reason.strip() else None)
        await db.commit()
    else:
        await include_chats(db, user.id, valid)
        await db.commit()
    result.done = [ChatRef(account_id=a, chat_id=c) for a, c in valid]
    return result
