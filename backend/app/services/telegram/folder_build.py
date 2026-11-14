"""Folders from a collection of groups (ADR-042): once the lead account is in the groups, put them into folders of the
account (several when they do not fit in one) and export a share link of each folder, so the other accounts can join
all of it with one request. A folder only takes chats the account is in (checked live: others are dropped)."""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient, utils
from telethon import errors as tg_errors
from telethon.tl.functions.chatlists import (
    EditExportedInviteRequest,
    ExportChatlistInviteRequest,
    GetExportedInvitesRequest,
)
from telethon.tl.functions.messages import GetDialogFiltersRequest, UpdateDialogFilterRequest
from telethon.tl.types import DialogFilter, InputChatlistDialogFilter, TextWithEntities

from app.core.tg_limits import FOLDER_TITLE_MAX, folder_capacity
from app.models import AccountChat, AccountFolder, Chat, GroupCollection, TgAccount
from app.services.ai import discovery as ai
from app.services.ai.generator import AiError, Usage, record_usage
from app.services.telegram.chats import sync_account_chats
from app.services.telegram.publisher import input_peer

log = logging.getLogger(__name__)

Namer = Callable[[str, list[str], str | None], Awaitable[tuple[str, Usage, str]]]


class BuildFailed(Exception):
    def __init__(self, code: str, text: str = "") -> None:
        super().__init__(text or code)
        self.code = code
        self.text = text or code


@dataclass(slots=True)
class BuildResult:
    folders: list[dict] = field(default_factory=list)
    missing: int = 0  # chosen groups the account is not in (a request waits for approval, a join failed)
    note: str | None = None  # why not everything was built
    skipped: int = 0  # groups that did not fit into an existing folder
    added: int = 0  # groups put into an existing folder


def _code(exc: BaseException) -> str:
    """The Telegram error name: Telethon has no class for some of them, then only `message` carries it."""
    return str(getattr(exc, "message", "") or type(exc).__name__.removesuffix("Error")).upper()


def chunks[T](items: list[T], size: int) -> list[list[T]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


async def _free_filter_id(client: TelegramClient) -> int:
    response = await client(GetDialogFiltersRequest())
    used = {f.id for f in getattr(response, "filters", response) if hasattr(f, "id")}
    return max(used | {1}) + 1


async def build_folders(
    db: AsyncSession,
    client: TelegramClient,
    account: TgAccount,
    collection: GroupCollection,
    *,
    namer: Namer = ai.folder_name,
) -> BuildResult:
    """Make the folders of the collection on the lead account. FloodWait propagates; the collection stays as it was
    when nothing could be built (`BuildFailed`). Commits."""
    await sync_account_chats(db, account, client)  # the new groups and their access hashes
    wanted = [c["tg_chat_id"] for c in collection.chats]
    rows = await db.execute(
        select(Chat, AccountChat)
        .join(AccountChat, AccountChat.chat_id == Chat.id)
        .where(AccountChat.account_id == account.id, AccountChat.is_member.is_(True), Chat.tg_chat_id.in_(wanted))
    )
    joined = {chat.tg_chat_id: (chat, link) for chat, link in rows}
    members = [joined[t] for t in wanted if t in joined]  # the order the user chose
    result = BuildResult(missing=len(wanted) - len(members))
    if not members:
        raise BuildFailed("NO_CHATS_JOINED", "The account is in none of the chosen groups")
    collection.chat_ids = [chat.id for chat, _ in members]
    if collection.target_folder_id is not None:
        return await _add_to_folder(db, client, account, collection, members, result)

    base = ai.clip_folder_name(collection.title, FOLDER_TITLE_MAX) if collection.title else ""
    if not base:
        try:
            base, usage, model = await namer(collection.topic, [chat.title for chat, _ in members], collection.language)
            await record_usage(db, collection.user_id, ai.KIND, model, usage)
        except AiError as exc:
            log.warning("Folder name by AI failed (%s): using the topic", exc.code)
            base = ai.clip_folder_name(collection.topic, FOLDER_TITLE_MAX) or "Groups"
    parts = chunks(members, folder_capacity(bool(account.is_premium)))
    for number, part in enumerate(parts, start=1):
        title = ai.numbered_name(base, number if len(parts) > 1 else 1, FOLDER_TITLE_MAX)
        peers = [input_peer(chat, link) for chat, link in part]
        filter_id = await _free_filter_id(client)
        try:
            await client(
                UpdateDialogFilterRequest(
                    id=filter_id,
                    filter=DialogFilter(
                        id=filter_id,
                        title=TextWithEntities(title, []),
                        pinned_peers=[],
                        include_peers=peers,
                        exclude_peers=[],
                    ),
                )
            )
        except tg_errors.FloodWaitError:
            raise
        except tg_errors.RPCError as exc:
            if "TOO_MUCH" in _code(exc):  # DIALOG_FILTERS_TOO_MUCH: the account has all the folders it may have
                result.note = "FOLDERS_LIMIT"
                break
            raise BuildFailed(_code(exc), str(exc)) from exc
        link: str | None = None
        try:
            exported = await client(
                ExportChatlistInviteRequest(chatlist=InputChatlistDialogFilter(filter_id), title=title, peers=peers)
            )
            link = exported.invite.url
        except tg_errors.FloodWaitError:
            raise
        except tg_errors.RPCError as exc:  # a share link is a bonus: the folder itself is made
            log.info("Folder %s of collection %s has no share link: %s", title, collection.id, exc)
            result.note = result.note or "NO_SHARE_LINK"
        result.folders.append(
            {
                "account_id": account.id,
                "tg_filter_id": filter_id,
                "title": title,
                "link": link,
                "chats_count": len(part),
            }
        )
    if not result.folders:
        raise BuildFailed(result.note or "NO_FOLDER", "No folder could be made")
    collection.folders = result.folders
    await db.commit()
    return result


async def _add_to_folder(
    db: AsyncSession,
    client: TelegramClient,
    account: TgAccount,
    collection: GroupCollection,
    members: list[tuple[Chat, AccountChat]],
    result: BuildResult,
) -> BuildResult:
    """Put the joined groups into an EXISTING folder of the account, up to what the folder holds (a regular account
    100 chats, Premium 200): the rest stays joined but outside the folder and is reported (`FOLDER_FULL`). Shared
    links of the folder are updated best-effort so the people who joined by them are offered the new chats."""
    folder = await db.get(AccountFolder, collection.target_folder_id)
    if folder is None or folder.account_id != account.id:
        raise BuildFailed("FOLDER_NOT_FOUND", "The folder is not a folder of this account")
    response = await client(GetDialogFiltersRequest())
    live = next(
        (f for f in getattr(response, "filters", response) if getattr(f, "id", None) == folder.tg_filter_id), None
    )
    if live is None or not hasattr(live, "include_peers"):
        raise BuildFailed("FOLDER_NOT_FOUND", "The folder no longer exists in Telegram")
    inside = {utils.get_peer_id(p) for p in live.include_peers}
    new = [(chat, link) for chat, link in members if chat.tg_chat_id not in inside]
    room = max(folder_capacity(bool(account.is_premium)) - len(live.include_peers), 0)
    take, rest = new[:room], new[room:]
    if take:
        live.include_peers = [*live.include_peers, *(input_peer(chat, link) for chat, link in take)]
        try:
            await client(UpdateDialogFilterRequest(id=live.id, filter=live))
        except tg_errors.FloodWaitError:
            raise
        except tg_errors.RPCError as exc:
            raise BuildFailed(_code(exc), str(exc)) from exc
        await _refresh_invites(client, live)
        folder.chat_ids = [*dict.fromkeys([*(folder.chat_ids or []), *(chat.id for chat, _ in take)])]
    result.added, result.skipped = len(take), len(rest)
    if rest:
        result.note = "FOLDER_FULL"
    result.folders = [
        {
            "account_id": account.id,
            "tg_filter_id": folder.tg_filter_id,
            "title": folder.title,
            "link": None,  # the other accounts join the new groups one by one, not the whole folder
            "chats_count": len(live.include_peers),
            "added": len(take),
        }
    ]
    collection.folders = result.folders
    await db.commit()
    return result


async def _refresh_invites(client: TelegramClient, live) -> None:  # noqa: ANN001 - a Telethon DialogFilter
    """The folder's share links list the chats they give: bring them up to date. Best effort, never fails the add."""
    try:
        chatlist = InputChatlistDialogFilter(live.id)
        invites = await client(GetExportedInvitesRequest(chatlist=chatlist))
        for invite in getattr(invites, "invites", []):
            slug = invite.url.rstrip("/").rsplit("/", 1)[-1]
            await client(EditExportedInviteRequest(chatlist=chatlist, slug=slug, peers=list(live.include_peers)))
    except tg_errors.FloodWaitError:
        raise
    except Exception as exc:  # noqa: BLE001 - the folder itself is updated
        log.info("Share links of folder %s not refreshed: %s", getattr(live, "id", "?"), exc)
