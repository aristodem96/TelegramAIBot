from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select
from telethon.tl import types as tl

from app.models import AccountFolder, Chat, TgAccount, User
from app.models.enums import AccountStatus, ChatType
from app.services.telegram import chats as chats_mod
from app.services.telegram.folders import (
    create_folder_link,
    fetch_folders,
    folder_chats,
    pull_folder_updates,
    refresh_folder_links,
    store_folders,
)

SG, G, CH = -1000000000011, -22, -1000000000033
CHATS = {SG: ChatType.SUPERGROUP, G: ChatType.GROUP, CH: ChatType.CHANNEL}
NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)


def title(text):
    return tl.TextWithEntities(text, [])


def folder(**kw):
    values = {"id": 2, "title": title("Work"), "pinned_peers": [], "include_peers": [], "exclude_peers": []} | kw
    return tl.DialogFilter(**values)


def chatlist():
    return tl.DialogFilterChatlist(
        id=3, title=title("Crypto"), pinned_peers=[], include_peers=[tl.InputPeerChannel(33, 1)]
    )


def test_folder_chats_listed_rules_and_exclusions() -> None:
    listed = folder(
        include_peers=[tl.InputPeerChannel(11, 1), tl.InputPeerUser(5, 1)], pinned_peers=[tl.InputPeerChat(22)]
    )
    assert folder_chats(listed, CHATS) == {SG, G}  # users are ignored
    rules = folder(broadcasts=True, groups=True, exclude_peers=[tl.InputPeerChat(22)])
    assert folder_chats(rules, CHATS) == {SG, CH}  # all groups and channels except the excluded one
    unknown = folder(include_peers=[tl.InputPeerChannel(999, 1)])
    assert folder_chats(unknown, CHATS) == set()  # chats the account is not in (not synced) are skipped
    shared = tl.DialogFilterChatlist(
        id=3, title=title("Crypto"), pinned_peers=[], include_peers=[tl.InputPeerChannel(33, 1)]
    )
    assert folder_chats(shared, CHATS) == {CH}


async def test_fetch_folders_skips_default() -> None:
    response = tl.messages.DialogFilters(filters=[
        tl.DialogFilterDefault(),
        folder(include_peers=[tl.InputPeerChat(22)], emoticon="💼"),
        chatlist(),
    ])  # fmt: skip

    async def client(request):
        return response

    work, crypto = await fetch_folders(client, CHATS)
    assert (work.title, work.emoticon, work.is_chatlist, work.chat_tg_ids) == ("Work", "💼", False, {G})
    assert crypto.is_chatlist and crypto.chat_tg_ids == {CH}


async def seed(db):
    user = User(email="u@x.io")
    db.add(user)
    await db.flush()
    account = TgAccount(user_id=user.id, tg_user_id=1, session_enc="x", status=AccountStatus.ACTIVE)
    chats = [Chat(tg_chat_id=tg, type=t, title=str(tg)) for tg, t in CHATS.items()]
    db.add_all([account, *chats])
    await db.commit()
    return account, {c.tg_chat_id: c.id for c in chats}


async def test_store_folders_replaces_and_deletes(db) -> None:
    from app.services.telegram.folders import FolderInfo

    account, ids = await seed(db)
    await store_folders(
        db, account, [FolderInfo(2, "Work", None, False, {SG, G}), FolderInfo(3, "Old", None, True, {CH})]
    )
    await db.commit()
    await store_folders(db, account, [FolderInfo(2, "Work 2", "💼", False, {SG})])  # "Old" was deleted in Telegram
    await db.commit()
    (work,) = await db.scalars(select(AccountFolder))
    assert (work.title, work.emoticon, work.chat_ids) == ("Work 2", "💼", [ids[SG]])


async def test_periodic_sync_is_spread(db, monkeypatch) -> None:
    monkeypatch.setattr(chats_mod.get_settings(), "tg_chats_sync_hours", 12)
    account, _ = await seed(db)
    assert await chats_mod.due_chat_syncs(db, NOW) == [account.id]  # never synced: due now
    account.chats_synced_at = NOW
    await db.commit()
    due_at = chats_mod.sync_due_at(account)
    assert NOW + timedelta(hours=12) <= due_at <= NOW + timedelta(hours=24)
    assert due_at == chats_mod.sync_due_at(account)  # stable per account
    assert await chats_mod.due_chat_syncs(db, due_at - timedelta(minutes=1)) == []
    assert await chats_mod.due_chat_syncs(db, due_at + timedelta(minutes=1)) == [account.id]
    account.paused_until = due_at + timedelta(hours=1)
    await db.commit()
    assert await chats_mod.due_chat_syncs(db, due_at + timedelta(minutes=1)) == []  # paused accounts wait
    assert await chats_mod.due_chat_syncs(db, NOW, limit=0) == []


def test_different_accounts_get_different_offsets() -> None:
    synced = SimpleNamespace(chats_synced_at=NOW)
    offsets = {chats_mod.sync_due_at(SimpleNamespace(id=i, chats_synced_at=synced.chats_synced_at)) for i in range(10)}
    assert len(offsets) == 10


async def _leave_world(db):
    from app.models import AccountChat

    user = User(email="leave@x.io")
    db.add(user)
    await db.flush()
    account = TgAccount(user_id=user.id, tg_user_id=1, session_enc="x", status=AccountStatus.ACTIVE)
    sg = Chat(tg_chat_id=-1000000000011, type=ChatType.SUPERGROUP, title="SG")
    grp = Chat(tg_chat_id=-22, type=ChatType.GROUP, title="G")
    nohash = Chat(tg_chat_id=-1000000000033, type=ChatType.SUPERGROUP, title="NoHash")
    db.add_all([account, sg, grp, nohash])
    await db.flush()
    db.add_all(
        [
            AccountChat(account_id=account.id, chat_id=sg.id, access_hash=77, is_member=True),
            AccountChat(account_id=account.id, chat_id=grp.id, is_member=True),
            AccountChat(account_id=account.id, chat_id=nohash.id, is_member=True),
        ]
    )
    return user, account, [sg, grp, nohash]


class FakeClient:
    def __init__(self, error=None):
        self.requests, self.error = [], error

    async def __call__(self, request):
        self.requests.append(request)
        if self.error:
            raise self.error
        return True


async def test_leave_shared_folder_leaves_its_groups_and_forgets_it(db) -> None:
    from sqlalchemy import select as sel

    from app.models import AccountChat, AccountEvent, AuditLog
    from app.services.telegram.folders import leave_folder

    user, account, chats = await _leave_world(db)
    folder = AccountFolder(account_id=account.id, tg_filter_id=3, title="Crypto", is_chatlist=True,
                           chat_ids=[c.id for c in chats])  # fmt: skip
    db.add(folder)
    await db.commit()
    tg = FakeClient()
    result = await leave_folder(db, tg, account, folder.id, leave_chats=True, actor_user_id=user.id)
    assert (result.status, result.chats_left, result.chats_without_peer) == ("left", 2, 1)
    (request,) = tg.requests
    assert request.chatlist.filter_id == 3
    assert sorted(type(p).__name__ for p in request.peers) == ["InputPeerChannel", "InputPeerChat"]
    links = {link.chat_id: link for link in await db.scalars(sel(AccountChat))}
    assert not links[chats[0].id].is_member and links[chats[0].id].excluded_reason == "left: folder"
    assert not links[chats[1].id].is_member
    assert links[chats[2].id].is_member  # no access hash: stays, reported
    assert await db.scalar(sel(AccountFolder)) is None
    assert len((await db.scalars(sel(AccountEvent))).all()) == 2
    assert (await db.scalar(sel(AuditLog).where(AuditLog.action == "folder.leave"))) is not None


async def test_leave_shared_folder_only_keeps_groups(db) -> None:
    from sqlalchemy import select as sel

    from app.models import AccountChat
    from app.services.telegram.folders import leave_folder

    user, account, chats = await _leave_world(db)
    folder = AccountFolder(account_id=account.id, tg_filter_id=3, title="Crypto", is_chatlist=True,
                           chat_ids=[c.id for c in chats])  # fmt: skip
    db.add(folder)
    await db.commit()
    tg = FakeClient()
    result = await leave_folder(db, tg, account, folder.id, leave_chats=False, actor_user_id=user.id)
    assert result.chats_left == 0 and tg.requests[0].peers == []
    assert all(link.is_member for link in await db.scalars(sel(AccountChat)))
    assert await db.scalar(sel(AccountFolder)) is None


async def test_leave_regular_folder_deletes_it_and_tolerates_gone_folder(db) -> None:
    from sqlalchemy import select as sel
    from telethon import errors as tg_errors
    from telethon.tl.functions.messages import UpdateDialogFilterRequest

    from app.services.telegram.folders import leave_folder

    user, account, chats = await _leave_world(db)
    folder = AccountFolder(account_id=account.id, tg_filter_id=2, title="Work", chat_ids=[chats[0].id])
    other = AccountFolder(account_id=account.id, tg_filter_id=4, title="Gone", chat_ids=[])
    db.add_all([folder, other])
    await db.commit()
    tg = FakeClient()
    result = await leave_folder(db, tg, account, folder.id, leave_chats=True, actor_user_id=user.id)
    request = tg.requests[0]
    assert isinstance(request, UpdateDialogFilterRequest) and request.id == 2 and request.filter is None
    assert result.status == "left" and result.chats_left == 0  # its groups are left by separate jobs
    gone = await leave_folder(
        db, FakeClient(tg_errors.FilterIdInvalidError(None)), account, other.id, leave_chats=False, actor_user_id=1
    )
    assert gone.status == "already_gone"
    assert (await db.scalars(sel(AccountFolder))).all() == []


# ---- share links of a folder (2026-11-22) ----


async def test_sync_reads_the_links_of_a_shared_folder() -> None:
    from telethon.tl.functions.chatlists import GetExportedInvitesRequest

    shared = tl.DialogFilterChatlist(id=7, title=title("Work"), pinned_peers=[], include_peers=[], has_my_invites=True)
    invites = SimpleNamespace(invites=[SimpleNamespace(url="https://t.me/addlist/abc")])
    asked = []

    async def client(request):
        asked.append(type(request))
        if isinstance(request, GetExportedInvitesRequest):
            return invites
        return SimpleNamespace(filters=[shared, folder(id=8)])

    result = await fetch_folders(client, {})
    links = {f.tg_filter_id: f.invite_links for f in result}
    assert links == {7: ["https://t.me/addlist/abc"], 8: None}  # a regular folder is not asked for links
    assert asked.count(GetExportedInvitesRequest) == 1


async def test_a_link_is_made_with_the_groups_of_the_folder(db) -> None:
    from telethon.tl.functions.chatlists import ExportChatlistInviteRequest

    _, account, (sg, grp, _nohash) = await _leave_world(db)
    f = AccountFolder(account_id=account.id, tg_filter_id=4, title="Work", is_chatlist=False, chat_ids=[sg.id, grp.id])
    db.add(f)
    await db.commit()
    made = []

    async def client(request):
        made.append(request)
        return SimpleNamespace(invite=SimpleNamespace(url="https://t.me/addlist/new"))

    url = await create_folder_link(db, client, account, f)
    assert url == "https://t.me/addlist/new" and f.invite_links == [url] and f.is_chatlist
    request = made[0]
    assert isinstance(request, ExportChatlistInviteRequest) and len(request.peers) == 2  # both groups of the folder


async def test_another_account_joins_the_chats_added_to_a_shared_folder() -> None:
    from telethon.tl.functions.chatlists import GetChatlistUpdatesRequest, JoinChatlistUpdatesRequest

    new_group = tl.Channel(id=55, title="New", photo=tl.ChatPhotoEmpty(), date=NOW, megagroup=True, access_hash=5)
    calls = []

    def fake(updates):
        async def client(request):
            calls.append(request)
            return updates if isinstance(request, GetChatlistUpdatesRequest) else True

        return client

    f = AccountFolder(account_id=1, tg_filter_id=3, title="Leads", is_chatlist=True)
    some = SimpleNamespace(missing_peers=[tl.PeerChannel(55)], chats=[new_group], users=[])
    assert await pull_folder_updates(fake(some), f) == 1
    join = calls[-1]
    assert isinstance(join, JoinChatlistUpdatesRequest) and join.peers[0].channel_id == 55
    calls.clear()
    assert await pull_folder_updates(fake(SimpleNamespace(missing_peers=[], chats=[], users=[])), f) == 0
    assert not any(isinstance(c, JoinChatlistUpdatesRequest) for c in calls)  # nothing new: no join


async def test_the_owner_puts_every_chat_of_the_folder_into_its_links(db, monkeypatch) -> None:
    from telethon.tl.functions.chatlists import EditExportedInviteRequest, GetExportedInvitesRequest

    from app.services.telegram import chats as chats_service

    async def no_sync(*args, **kwargs):
        return None

    monkeypatch.setattr(chats_service, "sync_account_chats", no_sync)
    _, account, (sg, grp, _nohash) = await _leave_world(db)
    f = AccountFolder(account_id=account.id, tg_filter_id=4, title="Leads", is_chatlist=True, chat_ids=[sg.id, grp.id])
    db.add(f)
    await db.commit()
    edits = []

    async def client(request):
        if isinstance(request, GetExportedInvitesRequest):
            return SimpleNamespace(invites=[SimpleNamespace(url="https://t.me/addlist/abc")])
        edits.append(request)
        return True

    assert await refresh_folder_links(db, client, account, f) == 2
    assert isinstance(edits[0], EditExportedInviteRequest) and edits[0].slug == "abc" and len(edits[0].peers) == 2
