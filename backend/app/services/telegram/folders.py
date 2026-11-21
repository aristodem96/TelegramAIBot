"""Chat folders of an account (Telegram Folders, incl. folders added by an addlist link): which synced chats are in
which folder. Updated together with the account's chats (ADR-022)."""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient, utils
from telethon import errors as tg_errors
from telethon.tl.functions.chatlists import (
    EditExportedInviteRequest,
    ExportChatlistInviteRequest,
    GetChatlistUpdatesRequest,
    GetExportedInvitesRequest,
    JoinChatlistUpdatesRequest,
    LeaveChatlistRequest,
)
from telethon.tl.functions.messages import GetDialogFiltersRequest, UpdateDialogFilterRequest
from telethon.tl.types import (
    DialogFilter,
    DialogFilterChatlist,
    InputChatlistDialogFilter,
    InputPeerChannel,
    InputPeerChat,
    PeerChannel,
    PeerChat,
    TypeInputPeer,
)

from app.models import AccountChat, AccountFolder, Chat, TgAccount
from app.models.enums import ChatType
from app.services.events import audit
from app.services.telegram.leave import mark_left

log = logging.getLogger(__name__)


@dataclass(slots=True)
class FolderInfo:
    tg_filter_id: int
    title: str
    emoticon: str | None
    is_chatlist: bool  # added by an addlist link (shared folder)
    chat_tg_ids: set[int] = field(default_factory=set)  # marked peer ids of synced chats in the folder
    invite_links: list[str] | None = None  # share links the account made; None = not read


def marked_id(peer: TypeInputPeer) -> int | None:
    if isinstance(peer, InputPeerChannel):
        return utils.get_peer_id(PeerChannel(peer.channel_id))
    if isinstance(peer, InputPeerChat):
        return utils.get_peer_id(PeerChat(peer.chat_id))
    return None  # users, bots, self: not chats we work with


def folder_chats(folder: DialogFilter | DialogFilterChatlist, chats: dict[int, ChatType]) -> set[int]:
    """Synced chats (marked id -> type) that belong to the folder: listed peers, plus rule flags of a regular folder
    ("all groups" / "all channels") minus excluded peers. Dynamic rules (muted / read / archived) are ignored."""
    listed = {marked_id(p) for p in [*folder.pinned_peers, *folder.include_peers]}
    result = {tg_id for tg_id in listed if tg_id in chats}
    if isinstance(folder, DialogFilter):
        for tg_id, chat_type in chats.items():
            if (folder.groups and chat_type in (ChatType.GROUP, ChatType.SUPERGROUP)) or (
                folder.broadcasts and chat_type == ChatType.CHANNEL
            ):
                result.add(tg_id)
        result -= {marked_id(p) for p in folder.exclude_peers}
    return result


async def fetch_folders(client: TelegramClient, chats: dict[int, ChatType]) -> list[FolderInfo]:
    response = await client(GetDialogFiltersRequest())
    folders = []
    for f in getattr(response, "filters", response):  # older layers return a plain list
        if not isinstance(f, DialogFilter | DialogFilterChatlist):
            continue  # DialogFilterDefault = "All chats"
        title = getattr(f.title, "text", f.title)
        info = FolderInfo(
            f.id, str(title)[:128], f.emoticon, isinstance(f, DialogFilterChatlist), folder_chats(f, chats)
        )
        if isinstance(f, DialogFilterChatlist) and f.has_my_invites:
            info.invite_links = await folder_links(client, f.id)
        folders.append(info)
    return folders


async def folder_links(client: TelegramClient, filter_id: int) -> list[str] | None:
    """The share links of a folder the account made (None when Telegram did not answer: the stored ones are kept)."""
    try:
        result = await client(GetExportedInvitesRequest(chatlist=InputChatlistDialogFilter(filter_id)))
    except tg_errors.FloodWaitError:
        raise
    except tg_errors.RPCError as exc:
        log.info("Links of folder %s not read: %s", filter_id, exc)
        return None
    return [i.url for i in result.invites if getattr(i, "url", None)]


async def create_folder_link(
    db: AsyncSession, client: TelegramClient, account: TgAccount, folder: AccountFolder
) -> str:
    """Make a share link of the folder (t.me/addlist/...) with the groups and channels in it, like a search-built
    folder gets (ADR-042). Telegram errors propagate (the caller tells the user); the link is stored. Commits."""
    peers = await _folder_peers(db, account, folder)
    if not peers:
        raise FolderLinkError("The folder has no groups or channels to share", code="FOLDER_EMPTY")
    exported = await client(
        ExportChatlistInviteRequest(
            chatlist=InputChatlistDialogFilter(folder.tg_filter_id), title=folder.title[:64], peers=peers
        )
    )
    url = exported.invite.url
    folder.invite_links = [*(folder.invite_links or []), url]
    folder.is_chatlist = True
    await db.commit()
    return url


async def _folder_peers(db: AsyncSession, account: TgAccount, folder: AccountFolder) -> list[TypeInputPeer]:
    from app.services.telegram.publisher import input_peer  # publisher imports a lot: not at the top

    rows = await db.execute(
        select(Chat, AccountChat)
        .join(AccountChat, AccountChat.chat_id == Chat.id)
        .where(
            AccountChat.account_id == account.id,
            AccountChat.is_member.is_(True),
            Chat.id.in_(folder.chat_ids or []),
            Chat.type.in_([ChatType.GROUP, ChatType.SUPERGROUP, ChatType.CHANNEL]),
        )
    )
    return [input_peer(chat, link) for chat, link in rows]


async def refresh_folder_links(
    db: AsyncSession, client: TelegramClient, account: TgAccount, folder: AccountFolder
) -> int:
    """The owner of a shared folder: its links get every chat now in the folder (chats added to a shared folder are
    not in its links by themselves, so the other accounts never see them). Returns how many chats the links hold."""
    from app.services.telegram.chats import sync_account_chats  # chats imports this module

    await sync_account_chats(db, account, client)  # the folder's chats as they are now in Telegram
    await db.refresh(folder)
    peers = await _folder_peers(db, account, folder)
    if not peers:
        raise FolderLinkError("The folder has no groups or channels to share", code="FOLDER_EMPTY")
    chatlist = InputChatlistDialogFilter(folder.tg_filter_id)
    result = await client(GetExportedInvitesRequest(chatlist=chatlist))
    urls = [i.url for i in result.invites if getattr(i, "url", None)]
    if not urls:
        raise FolderLinkError("The folder has no link yet", code="NO_FOLDER_LINK")
    for url in urls:
        await client(EditExportedInviteRequest(chatlist=chatlist, slug=url.rstrip("/").rsplit("/", 1)[-1], peers=peers))
    folder.invite_links = urls
    await db.commit()
    return len(peers)


async def pull_folder_updates(client: TelegramClient, folder: AccountFolder) -> int:
    """An account that has a shared folder by its link: join the chats the owner added since (one request).
    Returns how many were joined."""
    chatlist = InputChatlistDialogFilter(folder.tg_filter_id)
    updates = await client(GetChatlistUpdatesRequest(chatlist=chatlist))
    if not updates.missing_peers:
        return 0
    entities = {utils.get_peer_id(c): c for c in [*updates.chats, *updates.users]}
    peers = [utils.get_input_peer(entities[utils.get_peer_id(p)]) for p in updates.missing_peers
             if utils.get_peer_id(p) in entities]  # fmt: skip
    if peers:
        await client(JoinChatlistUpdatesRequest(chatlist=chatlist, peers=peers))
    return len(peers)


class FolderLinkError(ValueError):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


async def store_folders(db: AsyncSession, account: TgAccount, folders: list[FolderInfo]) -> None:
    """Replace the account's folders with the fresh list (folders deleted in Telegram disappear). Caller commits."""
    tg_ids = {tg_id for f in folders for tg_id in f.chat_tg_ids}
    chat_ids = {
        tg_id: chat_id
        for chat_id, tg_id in await db.execute(select(Chat.id, Chat.tg_chat_id).where(Chat.tg_chat_id.in_(tg_ids)))
    }
    existing = {
        f.tg_filter_id: f for f in await db.scalars(select(AccountFolder).where(AccountFolder.account_id == account.id))
    }
    now = datetime.now(UTC)
    for info in folders:
        row = existing.pop(info.tg_filter_id, None)
        if row is None:
            row = AccountFolder(account_id=account.id, tg_filter_id=info.tg_filter_id)
            db.add(row)
        row.title, row.emoticon, row.is_chatlist = info.title, info.emoticon, info.is_chatlist
        row.chat_ids = sorted(chat_ids[t] for t in info.chat_tg_ids if t in chat_ids)
        if info.invite_links is not None:
            row.invite_links = info.invite_links
        elif not info.is_chatlist:
            row.invite_links = None
        row.synced_at = now
    if existing:
        await db.execute(delete(AccountFolder).where(AccountFolder.id.in_([f.id for f in existing.values()])))


@dataclass(slots=True)
class FolderLeaveResult:
    status: str  # left / already_gone / skipped
    chats_left: int = 0
    chats_without_peer: int = 0  # members that could not be left (no access hash yet: re-sync the account)


def _input_peer(chat: Chat, link: AccountChat) -> TypeInputPeer | None:
    real_id, peer_type = utils.resolve_id(chat.tg_chat_id)
    if peer_type is PeerChat:
        return InputPeerChat(real_id)
    if peer_type is PeerChannel and link.access_hash is not None:
        return InputPeerChannel(real_id, link.access_hash)
    return None


async def leave_folder(
    db: AsyncSession,
    client: TelegramClient,
    account: TgAccount,
    folder_id: int,
    *,
    leave_chats: bool,
    actor_user_id: int | None,
) -> FolderLeaveResult:
    """Leave a folder of the account and forget it (ADR-041). A shared folder (addlist): one `LeaveChatlist`, which
    also takes the account out of the chosen groups (`leave_chats`). A regular folder: only the folder is deleted -
    its groups are left by separate `leave_chat` jobs queued by the API. FloodWait propagates. Commits."""
    folder = await db.get(AccountFolder, folder_id)
    if folder is None or folder.account_id != account.id:
        return FolderLeaveResult("skipped")
    left: list[tuple[Chat, AccountChat]] = []
    without_peer = 0
    gone = False
    try:
        if folder.is_chatlist:
            peers: list[TypeInputPeer] = []
            if leave_chats:
                rows = await db.execute(
                    select(Chat, AccountChat)
                    .join(AccountChat, AccountChat.chat_id == Chat.id)
                    .where(
                        AccountChat.account_id == account.id,
                        AccountChat.is_member.is_(True),
                        Chat.id.in_(folder.chat_ids or []),
                    )
                )
                for chat, link in rows:
                    peer = _input_peer(chat, link)
                    if peer is None:
                        without_peer += 1
                    else:
                        peers.append(peer)
                        left.append((chat, link))
            await client(LeaveChatlistRequest(InputChatlistDialogFilter(folder.tg_filter_id), peers))
        else:
            await client(UpdateDialogFilterRequest(id=folder.tg_filter_id))
    except tg_errors.FilterIdInvalidError:
        gone = True  # already removed in Telegram
    for chat, link in left:
        mark_left(db, account, chat, link, reason="folder", actor_user_id=actor_user_id)
    audit(db, actor_user_id, "folder.leave", "account_folder", folder.id, account_id=account.id, title=folder.title,
          shared=folder.is_chatlist, leave_chats=leave_chats, chats_left=len(left))  # fmt: skip
    await db.delete(folder)
    await db.commit()
    return FolderLeaveResult("already_gone" if gone else "left", len(left), without_peer)
