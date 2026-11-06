from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select
from telethon.tl import types as tl

from app.models import AccountFolder, Chat, TgAccount, User
from app.models.enums import AccountStatus, ChatType
from app.services.telegram import chats as chats_mod
from app.services.telegram.folders import fetch_folders, folder_chats, store_folders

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
