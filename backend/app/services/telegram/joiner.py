"""Joining groups, channels and chat folders; bulk join tasks executed by the worker (docs/modules/joining.md)."""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient, utils
from telethon import errors as tg_errors
from telethon.tl import types as tl
from telethon.tl.functions.channels import GetFullChannelRequest, JoinChannelRequest
from telethon.tl.functions.chatlists import CheckChatlistInviteRequest, JoinChatlistInviteRequest
from telethon.tl.functions.messages import CheckChatInviteRequest, GetDialogFiltersRequest, ImportChatInviteRequest

from app.core.config import get_settings
from app.models import CatalogEntry, JoinItem, JoinTask, TgAccount
from app.models.enums import (
    AccountEventType,
    AccountStatus,
    JoinItemStatus,
    JoinTaskStatus,
    LimitKind,
)
from app.services.billing.limits import check_limit
from app.services.events import account_event
from app.services.telegram import spam
from app.services.telegram.accounts import DEAD_SESSION_ERRORS
from app.services.telegram.errors import wait_seconds
from app.services.telegram.join_links import JoinLink, LinkError, LinkKind, parse_link

log = logging.getLogger(__name__)

# Pause after PeerFlood / restriction is unknown; remaining joins of the account in the task are stopped instead.
FLOOD_WAIT_MARGIN = 5  # seconds added to Telegram's FloodWait


def _now() -> datetime:
    return datetime.now(UTC)


# ---- errors ----


@dataclass(frozen=True, slots=True)
class JoinErrorInfo:
    code: str
    message: str
    hint: str
    action: str = "item"  # item: fail this item; wait: pause account and retry; stop: stop account's joins; dead


_BY_CLASS: dict[str, JoinErrorInfo] = {
    # Telegram froze the account (ADR-065): its joins stop; the pool's report marks the account itself.
    "FrozenMethodInvalidError": JoinErrorInfo(
        "ACCOUNT_FROZEN", "Telegram froze the account", "Appeal from the account page", "stop"
    ),
    "FrozenParticipantMissingError": JoinErrorInfo(
        "ACCOUNT_FROZEN", "Telegram froze the account", "Appeal from the account page", "stop"
    ),
    "AccountUnreachable": JoinErrorInfo(  # the pool could not reach Telegram (services/telegram/pool.py)
        "NO_CONNECTION", "No connection to Telegram for this account", "Check the account's proxy", "retry"
    ),
    "FloodWaitError": JoinErrorInfo(
        "FLOOD_WAIT", "Telegram limited joins for this account", "Joins continue after the pause", "wait"
    ),
    "PeerFloodError": JoinErrorInfo(
        "PEER_FLOOD", "Telegram restricted the account", "Check the account in @SpamBot", "stop"
    ),
    "UserRestrictedError": JoinErrorInfo(
        "ACCOUNT_RESTRICTED", "The account is restricted by Telegram", "Check the account in @SpamBot", "stop"
    ),
    "ChannelsTooMuchError": JoinErrorInfo(
        "CHANNELS_TOO_MUCH", "The account is in too many chats", "Leave unused chats or use a Premium account", "stop"
    ),
    "UserChannelsTooMuchError": JoinErrorInfo(
        "CHANNELS_TOO_MUCH", "The account is in too many chats", "Leave unused chats or use a Premium account", "stop"
    ),
    "InviteHashExpiredError": JoinErrorInfo("INVITE_EXPIRED", "The invite link has expired", "Ask for a new link"),
    "InviteHashInvalidError": JoinErrorInfo("INVITE_INVALID", "The invite link is invalid", "Check the link"),
    "InviteHashEmptyError": JoinErrorInfo("INVITE_INVALID", "The invite link is invalid", "Check the link"),
    "UsernameNotOccupiedError": JoinErrorInfo("NOT_FOUND", "No chat with this username", "Check the link"),
    "UsernameInvalidError": JoinErrorInfo("NOT_FOUND", "No chat with this username", "Check the link"),
    "ChannelPrivateError": JoinErrorInfo(
        "CHAT_PRIVATE", "The chat is private or the account was banned there", "Use an invite link"
    ),
    "UserBannedInChannelError": JoinErrorInfo("BANNED", "The account is banned in this chat", "Use another account"),
    "ChannelInvalidError": JoinErrorInfo("CHAT_INVALID", "The chat no longer exists", "Remove the link"),
    "ChatInvalidError": JoinErrorInfo("CHAT_INVALID", "The chat no longer exists", "Remove the link"),
    "UsersTooMuchError": JoinErrorInfo("CHAT_FULL", "The chat has reached its member limit", "Remove the link"),
}

# RPC errors without a dedicated Telethon class (chat folders), matched by message.
_BY_MESSAGE: dict[str, JoinErrorInfo] = {
    "INVITE_SLUG_EXPIRED": JoinErrorInfo("INVITE_EXPIRED", "The folder link has expired", "Ask for a new link"),
    "INVITE_SLUG_EMPTY": JoinErrorInfo("INVITE_INVALID", "The folder link is invalid", "Check the link"),
    "INVITE_SLUG_INVALID": JoinErrorInfo("INVITE_INVALID", "The folder link is invalid", "Check the link"),
    "CHATLISTS_TOO_MUCH": JoinErrorInfo(
        "CHATLISTS_TOO_MUCH", "The account has too many shared folders", "Remove a folder or use Premium", "stop"
    ),
    "FILTER_INCLUDE_TOO_MUCH": JoinErrorInfo(
        "FOLDER_TOO_BIG", "Too many chats in the account's folders", "Remove chats from folders or use Premium"
    ),
    "CHANNELS_TOO_MUCH": _BY_CLASS["ChannelsTooMuchError"],
}

NOT_A_GROUP = JoinErrorInfo("NOT_A_GROUP", "The link points to a user or bot, not a chat", "Check the link")


class JoinFailure(Exception):
    def __init__(self, info: JoinErrorInfo) -> None:
        super().__init__(info.message)
        self.info = info


def classify_join_error(exc: BaseException) -> JoinErrorInfo:
    if isinstance(exc, JoinFailure):
        return exc.info
    if isinstance(exc, DEAD_SESSION_ERRORS):
        return JoinErrorInfo("SESSION_DEAD", "Session was terminated", "Reconnect the account", "dead")
    if isinstance(exc, LinkError):
        return JoinErrorInfo("INVALID_LINK", str(exc), "Check the link")
    info = _BY_CLASS.get(type(exc).__name__)
    if info is not None:
        return info
    if isinstance(exc, tg_errors.RPCError):
        message = (exc.message or "").upper()
        if message in _BY_MESSAGE:
            return _BY_MESSAGE[message]
        return JoinErrorInfo(f"TG_{message or type(exc).__name__.upper()}"[:64], str(exc), "Contact support")
    return JoinErrorInfo("NETWORK", f"{type(exc).__name__}: {exc}", "Will retry automatically", "retry")


# ---- preview / join with a connected client ----


@dataclass(slots=True)
class ChatPreview:
    tg_chat_id: int
    title: str
    is_member: bool


@dataclass(slots=True)
class LinkPreview:
    link: JoinLink
    title: str
    already: bool = False
    request_needed: bool = False
    members_count: int | None = None
    chats: list[ChatPreview] = field(default_factory=list)  # chat folders only
    tg_chat_id: int | None = None  # marked id; unknown for an invite of a chat the account is not in
    broadcast: bool = False  # a channel (comments), not a group


@dataclass(slots=True)
class JoinOutcome:
    status: JoinItemStatus
    title: str | None = None
    joined_count: int = 0
    details: dict[str, Any] | None = None


def _text(value: Any) -> str:
    return getattr(value, "text", value) or ""


async def _resolve_chat(client: TelegramClient, username: str) -> Any:
    try:
        entity = await client.get_entity(username)
    except ValueError as exc:  # Telethon: 'No user has "x" as username' — the name is free, there is no such chat
        raise JoinFailure(_BY_CLASS["UsernameNotOccupiedError"]) from exc
    if isinstance(entity, tl.User):
        raise JoinFailure(NOT_A_GROUP)
    return entity


def _folder_chats(result: Any) -> tuple[str, list[ChatPreview], dict[int, Any]]:
    by_id = {utils.get_peer_id(c): c for c in result.chats}
    if isinstance(result, tl.chatlists.ChatlistInviteAlready):
        title = ""
        members = {utils.get_peer_id(p) for p in result.already_peers}
        peers = [*result.already_peers, *result.missing_peers]
    else:
        title = _text(result.title)
        members = set()
        peers = result.peers
    chats = []
    for peer in peers:
        chat_id = utils.get_peer_id(peer)
        chat = by_id.get(chat_id)
        chats.append(ChatPreview(chat_id, getattr(chat, "title", "") or str(chat_id), chat_id in members))
    return title, chats, by_id


async def preview_link(client: TelegramClient, link: JoinLink) -> LinkPreview:
    if link.kind == LinkKind.USERNAME:
        entity = await _resolve_chat(client, link.value)
        return LinkPreview(
            link,
            title=entity.title,
            tg_chat_id=utils.get_peer_id(entity),
            broadcast=bool(getattr(entity, "broadcast", False)),
            already=not getattr(entity, "left", True),
            members_count=getattr(entity, "participants_count", None),
            request_needed=bool(getattr(entity, "join_request", False)),
        )
    if link.kind == LinkKind.INVITE:
        r = await client(CheckChatInviteRequest(link.value))
        if isinstance(r, tl.ChatInviteAlready):
            return LinkPreview(link, title=r.chat.title, already=True, tg_chat_id=utils.get_peer_id(r.chat),
                               broadcast=bool(getattr(r.chat, "broadcast", False)))  # fmt: skip
        if isinstance(r, tl.ChatInvitePeek):
            return LinkPreview(link, title=r.chat.title, tg_chat_id=utils.get_peer_id(r.chat),
                               broadcast=bool(getattr(r.chat, "broadcast", False)))  # fmt: skip
        return LinkPreview(
            link,
            title=r.title,
            request_needed=bool(r.request_needed),
            members_count=r.participants_count,
            broadcast=bool(r.broadcast),
        )
    r = await client(CheckChatlistInviteRequest(link.value))
    title, chats, _ = _folder_chats(r)
    if not title and isinstance(r, tl.chatlists.ChatlistInviteAlready):
        title = await _own_folder_title(client, r.filter_id)  # Telegram gives no title for a folder one already has
    return LinkPreview(link, title=title, already=all(c.is_member for c in chats), chats=chats)


async def _own_folder_title(client: TelegramClient, filter_id: int) -> str:
    try:
        response = await client(GetDialogFiltersRequest())
    except tg_errors.RPCError:
        return ""
    for f in getattr(response, "filters", response):
        if getattr(f, "id", None) == filter_id:
            return str(_text(getattr(f, "title", "")))[:255]
    return ""


class NoDiscussion(Exception):
    """The channel has no discussion group (comments are off)."""


async def enter_discussion(client: TelegramClient, channel: Any) -> bool:
    """Join the discussion group of a channel (comments under its posts). True when it joined now, False when the
    account is already in it. Telegram errors propagate: InviteRequestSentError when the group admits by request."""
    full = await client(GetFullChannelRequest(channel))
    linked_id = getattr(full.full_chat, "linked_chat_id", None)
    group = next((c for c in full.chats if getattr(c, "id", None) == linked_id), None) if linked_id else None
    if group is None:
        raise NoDiscussion()
    if not getattr(group, "left", True):
        return False
    try:
        await client(JoinChannelRequest(group))
    except tg_errors.UserAlreadyParticipantError:
        return False
    return True


async def join_discussion(client: TelegramClient, channel: Any) -> bool:
    """Join the discussion group of a channel, so the account can comment under its posts (ADR-062). True when it
    joined now. Never fails the join of the channel itself: a refusal is only logged (FloodWait propagates)."""
    try:
        return await enter_discussion(client, channel)
    except NoDiscussion:
        return False
    except tg_errors.FloodWaitError:
        raise
    except tg_errors.InviteRequestSentError:
        return False
    except tg_errors.RPCError as exc:
        log.info("Discussion group of channel %s not joined: %s", getattr(channel, "id", "?"), exc)
        return False


async def join_link(client: TelegramClient, link: JoinLink, chat_filter: list[int] | None = None) -> JoinOutcome:
    """Join one link. Telegram errors are raised (classified by the caller). A channel by @username is joined with
    its discussion group (ADR-062): comments under its posts need it."""
    if link.kind == LinkKind.USERNAME:
        entity = await _resolve_chat(client, link.value)
        channel = bool(getattr(entity, "broadcast", False))
        if not getattr(entity, "left", True):
            extra = await join_discussion(client, entity) if channel else False
            if extra:
                return JoinOutcome(JoinItemStatus.JOINED, entity.title, joined_count=1)
            return JoinOutcome(JoinItemStatus.ALREADY, entity.title)
        try:
            await client(JoinChannelRequest(entity))
        except tg_errors.InviteRequestSentError:
            return JoinOutcome(JoinItemStatus.REQUESTED, entity.title)
        except tg_errors.UserAlreadyParticipantError:
            return JoinOutcome(JoinItemStatus.ALREADY, entity.title)
        joined = 1 + (await join_discussion(client, entity) if channel else 0)
        return JoinOutcome(JoinItemStatus.JOINED, entity.title, joined_count=joined)

    if link.kind == LinkKind.INVITE:
        r = await client(CheckChatInviteRequest(link.value))
        if isinstance(r, tl.ChatInviteAlready):
            return JoinOutcome(JoinItemStatus.ALREADY, r.chat.title)
        title = r.chat.title if isinstance(r, tl.ChatInvitePeek) else r.title
        try:
            await client(ImportChatInviteRequest(link.value))
        except tg_errors.InviteRequestSentError:
            return JoinOutcome(JoinItemStatus.REQUESTED, title)
        except tg_errors.UserAlreadyParticipantError:
            return JoinOutcome(JoinItemStatus.ALREADY, title)
        return JoinOutcome(JoinItemStatus.JOINED, title, joined_count=1)

    r = await client(CheckChatlistInviteRequest(link.value))
    title, chats, by_id = _folder_chats(r)
    wanted = set(chat_filter) if chat_filter else None
    to_join = [
        c for c in chats if not c.is_member and c.tg_chat_id in by_id and (wanted is None or c.tg_chat_id in wanted)
    ]
    if not to_join:
        return JoinOutcome(JoinItemStatus.ALREADY, title or None, details={"chats": []})
    peers = [utils.get_input_peer(by_id[c.tg_chat_id]) for c in to_join]
    await client(JoinChatlistInviteRequest(link.value, peers))
    return JoinOutcome(
        JoinItemStatus.JOINED,
        title or None,
        joined_count=len(to_join),
        details={"chats": [{"tg_chat_id": c.tg_chat_id, "title": c.title} for c in to_join]},
    )


# ---- tasks ----


class JoinTaskError(ValueError):
    pass


async def create_join_task(
    db: AsyncSession,
    user_id: int,
    account_ids: list[int],
    links: list[str],
    *,
    chat_filter: list[int] | None = None,
    interval_seconds: int | None = None,
    now: datetime | None = None,
    hidden_links: dict[str, str] | None = None,
    catalog_entries: dict[str, int] | None = None,
    skip: set[tuple[int, str]] | None = None,
) -> JoinTask:
    """Validate links/accounts and plan items: accounts run in parallel, links of one account one after another.
    Catalog joins (ADR-031): `hidden_links` (link -> title shown instead), `catalog_entries` (link -> entry id) and
    `skip` (account id, link) pairs whose account is already in the chat."""
    now = now or _now()
    parsed: list[JoinLink] = []
    errors = []
    for raw in links:
        try:
            link = parse_link(raw)
        except LinkError as exc:
            errors.append(str(exc))
            continue
        if link not in parsed:
            parsed.append(link)
    if errors:
        raise JoinTaskError("; ".join(errors))
    if not parsed:
        raise JoinTaskError("No links")

    ids = list(dict.fromkeys(account_ids))
    accounts = list(await db.scalars(select(TgAccount).where(TgAccount.id.in_(ids), TgAccount.user_id == user_id)))
    missing = set(ids) - {a.id for a in accounts}
    if missing or not ids:
        raise JoinTaskError(f"Accounts not found: {sorted(missing)}" if missing else "No accounts")
    skip = skip or set()
    for account in accounts:  # groups of the account plus queued joins must stay within the plan
        add = sum((account.id, str(link)) not in skip for link in parsed)
        if add:
            await check_limit(db, user_id, LimitKind.CHATS_PER_ACCOUNT, add=add, account_id=account.id)

    interval = int(get_settings().tg_join_interval if interval_seconds is None else interval_seconds)
    task = JoinTask(
        user_id=user_id,
        links=[str(link) for link in parsed],
        chat_filter=chat_filter or None,
        interval_seconds=interval,
        hidden_links=hidden_links or None,
    )
    for account in sorted(accounts, key=lambda a: a.id):
        start = max(now, account.last_join_at + timedelta(seconds=interval)) if account.last_join_at else now
        todo = [link for link in parsed if (account.id, str(link)) not in skip]
        for i, link in enumerate(todo):
            task.items.append(
                JoinItem(
                    account_id=account.id,
                    link=str(link),
                    kind=link.kind.value,
                    catalog_entry_id=(catalog_entries or {}).get(str(link)),
                    scheduled_at=start + timedelta(seconds=i * interval),
                )
            )
    if not task.items:
        raise JoinTaskError("Every account is already in these chats")
    db.add(task)
    await db.flush()
    return task


@dataclass(slots=True)
class ItemRun:
    result: str  # noop / deferred / item status / retry
    sync_account: bool = False  # account finished its joins in this task with new chats -> sync its chats
    spam_check: bool = False  # likely spam block: the worker asks @SpamBot about the account (ADR-019)
    spam_flood: bool = False  # the check is caused by a long FloodWait (possible "mute")


def _finish(item: JoinItem, status: JoinItemStatus, now: datetime, info: JoinErrorInfo | None = None) -> None:
    item.status = status
    item.done_at = now
    if info is not None:
        item.error_code, item.error_text = info.code, f"{info.message}. {info.hint}"


async def _pending_items(db: AsyncSession, task_id: int, account_id: int | None = None) -> list[JoinItem]:
    query = select(JoinItem).where(JoinItem.task_id == task_id, JoinItem.status == JoinItemStatus.PENDING)
    if account_id is not None:
        query = query.where(JoinItem.account_id == account_id)
    return list(await db.scalars(query))


async def _stop_account_items(db: AsyncSession, item: JoinItem, info: JoinErrorInfo, now: datetime) -> None:
    for other in await _pending_items(db, item.task_id, item.account_id):
        if other.id != item.id:
            _finish(other, JoinItemStatus.FAILED, now, info)


async def run_join_item(db: AsyncSession, item_id: int, client: TelegramClient, now: datetime | None = None) -> ItemRun:
    """Execute one join item with the account's connected client. Commits."""
    now = now or _now()
    # Read the state as it is NOW. The job loaded the rows before it waited for the account, and the jobs ahead of it
    # may have changed them since (a FloodWait pause, the time of the last join): a stale copy joins again at once.
    item = await db.get(JoinItem, item_id, populate_existing=True)
    if item is None or item.status != JoinItemStatus.PENDING:
        return ItemRun("noop")
    task = await db.get(JoinTask, item.task_id)
    account = await db.get(TgAccount, item.account_id, populate_existing=True)
    assert task is not None and account is not None

    if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        info = JoinErrorInfo("ACCOUNT_DEAD", "The account is not connected", "Reconnect the account", "dead")
        _finish(item, JoinItemStatus.FAILED, now, info)
        await _stop_account_items(db, item, info, now)
        return await _complete(db, task, item, now)
    if account.paused_until and account.paused_until > now:
        item.scheduled_at = account.paused_until
        await db.commit()
        return ItemRun("deferred")
    next_allowed = account.last_join_at + timedelta(seconds=task.interval_seconds) if account.last_join_at else now
    if next_allowed > now:
        item.scheduled_at = next_allowed
        await db.commit()
        return ItemRun("deferred")

    item.attempts += 1
    try:
        outcome = await join_link(client, parse_link(item.link), task.chat_filter)
    except Exception as exc:  # every Telegram/network error is classified
        info = classify_join_error(exc)
        account.last_join_at = now
        if spam.note_error(account, exc):  # unexplained BadRequests in a row: likely spam block, the link is fine
            spam.hold_for_check(db, account, "join", exc, now)
            item.scheduled_at = account.paused_until
            await db.commit()
            return ItemRun("deferred", spam_check=True)
        if info.action == "wait":
            seconds = (wait_seconds(exc) or 60) + FLOOD_WAIT_MARGIN
            account.status = AccountStatus.PAUSED
            account.paused_until = now + timedelta(seconds=seconds)
            account.last_error = "FLOOD_WAIT"
            account_event(db, account.id, AccountEventType.FLOOD_WAIT, seconds=seconds, during="join")
            item.scheduled_at = account.paused_until
            await db.commit()
            flood = spam.flood_needs_check(wait_seconds(exc))
            return ItemRun("deferred", spam_check=flood, spam_flood=flood)
        if info.action == "retry" and item.attempts < 3:
            item.scheduled_at = now + timedelta(seconds=60)
            await db.commit()
            return ItemRun("retry")
        if info.action == "dead":
            account_event(db, account.id, AccountEventType.STATUS_CHANGED, old=account.status, new="dead")
            account.status = AccountStatus.DEAD
            account.last_error = info.code
        _finish(item, JoinItemStatus.FAILED, now, info)
        if info.action in ("stop", "dead"):
            await _stop_account_items(db, item, info, now)
        if item.catalog_entry_id is not None and info.code in LINK_BROKEN_CODES:
            await _flag_catalog_entry(db, item.catalog_entry_id, info.code)
        run = await _complete(db, task, item, now)
        run.spam_check = info.code in ("PEER_FLOOD", "ACCOUNT_RESTRICTED")
        return run

    if outcome.status != JoinItemStatus.ALREADY:
        account.last_join_at = now
    spam.note_success(account)
    if account.status == AccountStatus.PAUSED:
        account.status, account.paused_until = AccountStatus.ACTIVE, None
    item.title = (outcome.title or "")[:255] or None
    item.joined_count = outcome.joined_count
    item.details = outcome.details
    _finish(item, outcome.status, now)
    return await _complete(db, task, item, now)


# Errors that mean the link itself is broken (not this account's problem): a catalog entry needs the admin's check.
LINK_BROKEN_CODES = {"INVITE_EXPIRED", "INVITE_INVALID", "NOT_FOUND", "NOT_A_GROUP", "CHAT_INVALID", "CHAT_FULL"}


async def _flag_catalog_entry(db: AsyncSession, entry_id: int, code: str) -> None:
    entry = await db.get(CatalogEntry, entry_id)
    if entry is not None:
        entry.needs_check, entry.check_error = True, code


async def _complete(db: AsyncSession, task: JoinTask, item: JoinItem, now: datetime) -> ItemRun:
    """Finish the task when nothing is pending; tell the worker to sync chats of an account that is done."""
    await db.flush()
    account_left = await _pending_items(db, task.id, item.account_id)
    sync = False
    if not account_left:
        joined = await db.scalar(
            select(func.count())
            .select_from(JoinItem)
            .where(
                JoinItem.task_id == task.id,
                JoinItem.account_id == item.account_id,
                JoinItem.status == JoinItemStatus.JOINED,
            )
        )
        sync = bool(joined)
    if task.status == JoinTaskStatus.ACTIVE and not await _pending_items(db, task.id):
        task.status, task.finished_at = JoinTaskStatus.DONE, now
    await db.commit()
    return ItemRun(item.status.value, sync_account=sync)


async def cancel_join_task(db: AsyncSession, task_id: int, now: datetime | None = None) -> int:
    now = now or _now()
    task = await db.get(JoinTask, task_id)
    if task is None:
        raise JoinTaskError(f"Join task #{task_id} not found")
    pending = await _pending_items(db, task_id)
    for item in pending:
        _finish(item, JoinItemStatus.SKIPPED, now)
    if task.status == JoinTaskStatus.ACTIVE:
        task.status, task.finished_at = JoinTaskStatus.CANCELLED, now
    await db.commit()
    return len(pending)


async def due_join_items(db: AsyncSession, now: datetime, limit: int) -> list[JoinItem]:
    return list(
        await db.scalars(
            select(JoinItem)
            .where(JoinItem.status == JoinItemStatus.PENDING, JoinItem.scheduled_at <= now)
            .order_by(JoinItem.scheduled_at)
            .limit(limit)
        )
    )


def join_job_id(item: JoinItem) -> str:
    return f"join:{item.id}:{item.attempts}:{int(item.scheduled_at.timestamp())}"
