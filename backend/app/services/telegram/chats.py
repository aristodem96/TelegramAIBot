"""Synchronisation of an account's groups and channels: Chat + AccountChat (membership, rights, slow mode).

Channels without a discussion group are stored too (linked_chat_id = NULL): they are not campaign targets,
only a place for idle-time account activity (reading, views, reactions; ADR-018)."""

import asyncio
import logging
import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient, utils
from telethon import errors as tg_errors
from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.types import Channel, InputPeerChannel, InputPeerChat, PeerChannel
from telethon.tl.types import Chat as TgChat

from app.core.config import get_settings
from app.models import AccountChat, Chat, TgAccount
from app.models.enums import AccountEventType, AccountStatus, ChatType
from app.services.events import account_event
from app.services.telegram.accounts import DEAD_SESSION_ERRORS, AccountError, apply_profile
from app.services.telegram.client import client_for_account
from app.services.telegram.country import fetch_login_place
from app.services.telegram.folders import fetch_folders, store_folders
from app.services.telegram.rights import RIGHT_NAMES, banned_rights_to_dict, effective_rights

log = logging.getLogger(__name__)

# Pause between GetFullChannel calls (only for groups with slow mode enabled) to avoid FloodWait.
FULL_CHANNEL_DELAY = 1.0


@dataclass
class GroupInfo:
    tg_chat_id: int
    type: ChatType
    title: str
    username: str | None
    members_count: int | None
    slowmode_seconds: int
    default_banned_rights: dict[str, bool] | None
    rights: dict[str, bool]
    access_hash: int | None = None
    linked_chat_id: int | None = None  # CHANNEL: marked id of the discussion group (None: no comments)


@dataclass
class SyncResult:
    added: int = 0
    updated: int = 0
    left: int = 0
    groups: list[GroupInfo] = field(default_factory=list)


def _now() -> datetime:
    return datetime.now(UTC)


async def _slowmode_seconds(client: TelegramClient, entity: Channel) -> int:
    if not entity.slowmode_enabled:
        return 0
    full = await client(GetFullChannelRequest(entity))
    await asyncio.sleep(FULL_CHANNEL_DELAY)
    return full.full_chat.slowmode_seconds or 0


def _plain_channel(channel: Channel, members_count: int | None = None) -> GroupInfo:
    """Channel without comments: the account can only read it (activity), never post there."""
    return GroupInfo(
        tg_chat_id=utils.get_peer_id(channel),
        access_hash=channel.access_hash,
        type=ChatType.CHANNEL,
        title=channel.title,
        username=channel.username,
        members_count=members_count if members_count is not None else channel.participants_count,
        slowmode_seconds=0,
        default_banned_rights=None,
        rights=dict.fromkeys(RIGHT_NAMES, False)
        | {
            "is_admin": bool(channel.creator or channel.admin_rights),
            "slowmode_applies": False,
            "comments_enabled": False,
            "join_required": False,
        },
    )


async def _channel_info(client: TelegramClient, channel: Channel) -> GroupInfo:
    """Channel info. With a discussion group, send rights/slow mode come from that group (comments),
    admin status (informational) from the channel itself."""
    if not channel.has_link:
        return _plain_channel(channel)
    full = await client(GetFullChannelRequest(channel))
    await asyncio.sleep(FULL_CHANNEL_DELAY)
    linked_id = full.full_chat.linked_chat_id
    discussion = next((c for c in full.chats if isinstance(c, Channel) and c.id == linked_id), None)
    if discussion is None:
        return _plain_channel(channel, full.full_chat.participants_count)

    rights = effective_rights(
        is_creator=bool(discussion.creator),
        admin_rights=discussion.admin_rights,
        default_banned=discussion.default_banned_rights,
        user_banned=discussion.banned_rights,
    )
    slowmode = 0 if rights["is_admin"] else await _slowmode_seconds(client, discussion)
    rights["is_admin"] = bool(channel.creator or channel.admin_rights)
    rights["comments_enabled"] = True
    rights["join_required"] = bool(getattr(discussion, "join_to_send", False) and discussion.left)
    return GroupInfo(
        tg_chat_id=utils.get_peer_id(channel),
        access_hash=channel.access_hash,
        linked_chat_id=utils.get_peer_id(discussion),
        type=ChatType.CHANNEL,
        title=channel.title,
        username=channel.username,
        members_count=full.full_chat.participants_count,
        slowmode_seconds=slowmode,
        default_banned_rights=banned_rights_to_dict(discussion.default_banned_rights),
        rights=rights,
    )


async def live_rights(client: TelegramClient, chat: Chat, link: AccountChat) -> dict | None:
    """What the account may do in ONE chat right now, read from Telegram (the same rules as the sync of all chats).
    None when it cannot be told (no access hash for a supergroup). Errors of Telegram propagate."""
    real_id, kind = utils.resolve_id(chat.tg_chat_id)
    if kind is PeerChannel:
        if link.access_hash is None:
            return None
        entity = await client.get_entity(InputPeerChannel(real_id, link.access_hash))
    else:
        entity = await client.get_entity(InputPeerChat(real_id))
    if isinstance(entity, TgChat):
        return effective_rights(
            is_creator=bool(entity.creator),
            admin_rights=entity.admin_rights,
            default_banned=entity.default_banned_rights,
        )
    if isinstance(entity, Channel) and entity.broadcast:
        return (await _channel_info(client, entity)).rights
    if isinstance(entity, Channel):
        return effective_rights(
            is_creator=bool(entity.creator),
            admin_rights=entity.admin_rights,
            default_banned=entity.default_banned_rights,
            user_banned=entity.banned_rights,
        )
    return None


async def fetch_groups(client: TelegramClient) -> list[GroupInfo]:
    """Groups/supergroups and channels the account is in (channels with or without comments)."""
    groups: list[GroupInfo] = []
    async for dialog in client.iter_dialogs():
        entity = dialog.entity
        if isinstance(entity, TgChat):
            if entity.deactivated or entity.left or getattr(entity, "migrated_to", None):
                continue
            chat_type, slowmode, banned = ChatType.GROUP, 0, None
        elif isinstance(entity, Channel) and (entity.megagroup or entity.gigagroup):
            if entity.left:
                continue
            chat_type, slowmode, banned = (
                ChatType.SUPERGROUP,
                await _slowmode_seconds(client, entity),
                entity.banned_rights,
            )
        elif isinstance(entity, Channel) and entity.broadcast:
            if entity.left:
                continue
            groups.append(await _channel_info(client, entity))
            continue
        else:
            continue

        groups.append(
            GroupInfo(
                tg_chat_id=utils.get_peer_id(entity),
                access_hash=getattr(entity, "access_hash", None),
                type=chat_type,
                title=entity.title,
                username=getattr(entity, "username", None),
                members_count=getattr(entity, "participants_count", None),
                slowmode_seconds=slowmode,
                default_banned_rights=banned_rights_to_dict(entity.default_banned_rights),
                rights=effective_rights(
                    is_creator=bool(entity.creator),
                    admin_rights=entity.admin_rights,
                    default_banned=entity.default_banned_rights,
                    user_banned=banned,
                ),
            )
        )
    return groups


async def _store(db: AsyncSession, account: TgAccount, groups: list[GroupInfo]) -> SyncResult:
    result = SyncResult(groups=groups)
    existing_chats = {
        c.tg_chat_id: c
        for c in await db.scalars(select(Chat).where(Chat.tg_chat_id.in_([g.tg_chat_id for g in groups])))
    }
    links = {
        link.chat_id: link for link in await db.scalars(select(AccountChat).where(AccountChat.account_id == account.id))
    }
    seen_chat_ids: set[int] = set()

    for g in groups:
        chat = existing_chats.get(g.tg_chat_id)
        if chat is None:
            chat = Chat(tg_chat_id=g.tg_chat_id)
            db.add(chat)
        chat.type = g.type
        chat.title = g.title
        chat.username = g.username
        if g.members_count is not None:
            chat.members_count = g.members_count
        chat.slowmode_seconds = g.slowmode_seconds
        chat.default_banned_rights = g.default_banned_rights
        chat.linked_chat_id = g.linked_chat_id
        await db.flush()
        seen_chat_ids.add(chat.id)

        link = links.get(chat.id)
        if link is None:
            link = AccountChat(account_id=account.id, chat_id=chat.id)
            db.add(link)
            result.added += 1
        else:
            result.updated += 1
        # is_excluded is a user decision: sync never changes it.
        link.is_member = True
        link.is_admin = bool(g.rights["is_admin"])
        link.access_hash = g.access_hash
        link.rights = g.rights

    for chat_id, link in links.items():
        if chat_id not in seen_chat_ids and link.is_member:
            link.is_member = False
            result.left += 1
    return result


async def sync_account_chats(db: AsyncSession, account: TgAccount, client: TelegramClient | None = None) -> SyncResult:
    """Sync with a connected client (worker pool) or with a temporary connection (CLI)."""
    own_client = client is None
    client = client or client_for_account(account)
    try:
        if own_client:
            await client.connect()
        if not await client.is_user_authorized():
            raise tg_errors.AuthKeyUnregisteredError(request=None)
        me = await client.get_me()
        place = await fetch_login_place(client)
        groups = await fetch_groups(client)
        try:
            folders = await fetch_folders(client, {g.tg_chat_id: g.type for g in groups})
        except (tg_errors.FloodWaitError, *DEAD_SESSION_ERRORS):
            raise
        except tg_errors.RPCError as exc:  # folders are optional: chats are still synced
            log.warning("Cannot fetch folders of account %s: %s", account.id, exc)
            folders = None
    except tg_errors.FloodWaitError as exc:
        account.status = AccountStatus.PAUSED
        account.paused_until = _now() + timedelta(seconds=exc.seconds)
        account_event(db, account.id, AccountEventType.FLOOD_WAIT, seconds=exc.seconds, during="chats_sync")
        await db.commit()
        raise AccountError(f"FloodWait {exc.seconds} s during sync, account paused") from exc
    except DEAD_SESSION_ERRORS as exc:
        account_event(db, account.id, AccountEventType.STATUS_CHANGED, old=account.status, new="dead")
        account.status = AccountStatus.DEAD
        account.last_error = type(exc).__name__
        await db.commit()
        raise AccountError(f"Session is dead: {type(exc).__name__}") from exc
    finally:
        if own_client:
            await client.disconnect()

    apply_profile(db, account, me, place)  # name, @username, Premium, country: as the "Refresh" button does

    result = await _store(db, account, groups)
    if folders is not None:
        await db.flush()
        await store_folders(db, account, folders)
    account.chats_synced_at = _now()
    account_event(
        db, account.id, AccountEventType.CHATS_SYNCED, total=len(groups), added=result.added, left=result.left,
        folders=len(folders) if folders is not None else None,
    )  # fmt: skip
    await db.commit()
    return result


def sync_due_at(account: TgAccount) -> datetime | None:
    """When the account's chats are synced again: every N hours plus a stable per-account offset of up to N hours,
    so accounts never re-sync all at once. None = never synced (due now)."""
    if account.chats_synced_at is None:
        return None
    hours = get_settings().tg_chats_sync_hours
    offset = random.Random(account.id).uniform(0, hours)
    return account.chats_synced_at + timedelta(hours=hours + offset)


async def due_chat_syncs(db: AsyncSession, now: datetime | None = None, limit: int | None = None) -> list[int]:
    """Active accounts whose periodic chats/folders sync has come (oldest first)."""
    now = now or _now()
    limit = get_settings().tg_chats_sync_per_tick if limit is None else limit
    if limit <= 0:
        return []
    earliest = now - timedelta(hours=get_settings().tg_chats_sync_hours)  # nobody is due before N hours
    accounts = await db.scalars(
        select(TgAccount)
        .where(
            TgAccount.status == AccountStatus.ACTIVE,
            or_(TgAccount.chats_synced_at.is_(None), TgAccount.chats_synced_at <= earliest),
        )
        .order_by(TgAccount.chats_synced_at.nulls_first())
    )
    due = []
    for account in accounts:
        if account.paused_until and account.paused_until > now:
            continue
        at = sync_due_at(account)
        if at is not None and at > now:
            continue
        due.append(account.id)
        if len(due) >= limit:
            break
    return due
