from types import SimpleNamespace

import pytest
from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl.functions.chatlists import ExportChatlistInviteRequest
from telethon.tl.functions.messages import GetDialogFiltersRequest, UpdateDialogFilterRequest

from app.models import AccountChat, AiUsage, Chat, GroupCollection, TgAccount, User
from app.models.enums import AccountStatus, ChatType
from app.services.ai import discovery as ai
from app.services.ai.generator import AiError, Usage
from app.services.telegram import folder_build as fb


class FakeTg:
    def __init__(self, *, link_error=None, filters_error_from=None):
        self.requests = []
        self.link_error = link_error
        self.filters_error_from = filters_error_from  # the n-th folder (1-based) is refused as "too much"
        self.made = 0

    async def __call__(self, request):
        self.requests.append(request)
        if isinstance(request, GetDialogFiltersRequest):
            return SimpleNamespace(filters=[SimpleNamespace(id=i) for i in range(2, 2 + self.made)])
        if isinstance(request, UpdateDialogFilterRequest):
            if self.filters_error_from and self.made + 1 >= self.filters_error_from:
                raise tg_errors.RPCError(None, "DIALOG_FILTERS_TOO_MUCH", 400)
            self.made += 1
            return True
        if isinstance(request, ExportChatlistInviteRequest):
            if self.link_error:
                raise self.link_error
            return SimpleNamespace(invite=SimpleNamespace(url=f"https://t.me/addlist/slug{self.made}"))
        raise AssertionError(request)


def namer(name="Крипта"):
    async def inner(topic, titles, language):
        return name, Usage(10, 2), "m"

    return inner


async def failing_namer(topic, titles, language):
    raise AiError("AI_UNAVAILABLE", "down")


@pytest.fixture(autouse=True)
def no_sync(monkeypatch):
    async def noop(db, account, client=None):
        return None

    monkeypatch.setattr(fb, "sync_account_chats", noop)


async def world(db, *, joined=5, wanted=5, title="", topic="криптовалюта"):
    user = User(email="fb@x.io")
    db.add(user)
    await db.flush()
    account = TgAccount(user_id=user.id, tg_user_id=1, session_enc="x", status=AccountStatus.ACTIVE)
    db.add(account)
    chats = [Chat(tg_chat_id=-1001000000000 - i, type=ChatType.SUPERGROUP, title=f"Chat {i}") for i in range(wanted)]
    db.add_all(chats)
    await db.flush()
    for chat in chats[:joined]:
        db.add(
            AccountChat(account_id=account.id, chat_id=chat.id, access_hash=chat.tg_chat_id % 1000 + 5, is_member=True)
        )
    collection = GroupCollection(
        user_id=user.id, topic=topic, title=title, language="uk", lead_account_id=account.id, account_ids=[account.id],
        chats=[{"tg_chat_id": c.tg_chat_id, "username": f"chat{i}group", "title": c.title}
               for i, c in enumerate(chats)],
    )  # fmt: skip
    db.add(collection)
    await db.commit()
    return account, collection


async def test_one_folder_named_by_the_ai_with_a_share_link(db) -> None:
    account, collection = await world(db)
    tg = FakeTg()
    result = await fb.build_folders(db, tg, account, collection, namer=namer())
    assert [(f["title"], f["chats_count"], f["link"]) for f in result.folders] == [
        ("Крипта", 5, "https://t.me/addlist/slug1")
    ]
    update = next(r for r in tg.requests if isinstance(r, UpdateDialogFilterRequest))
    assert update.id == 2 and update.filter.title.text == "Крипта" and len(update.filter.include_peers) == 5
    export = next(r for r in tg.requests if isinstance(r, ExportChatlistInviteRequest))
    assert export.chatlist.filter_id == 2 and len(export.peers) == 5
    assert collection.folders == result.folders and len(collection.chat_ids) == 5
    assert await db.scalar(select(AiUsage.kind)) == "discovery"  # the naming tokens, outside the user's AI limit


async def test_the_users_title_wins_and_is_cut_to_twelve_characters(db) -> None:
    account, collection = await world(db, title="Моя велика папка")
    result = await fb.build_folders(db, FakeTg(), account, collection, namer=failing_namer)  # the AI is not asked
    assert result.folders[0]["title"] == "Моя велика п"
    assert len(result.folders[0]["title"]) <= 12


async def test_too_many_chats_go_into_several_numbered_folders(db, monkeypatch) -> None:
    monkeypatch.setattr(fb, "folder_capacity", lambda premium: 2)
    account, collection = await world(db)
    tg = FakeTg()
    result = await fb.build_folders(db, tg, account, collection, namer=namer("Крипто чати"))
    assert [(f["title"], f["chats_count"]) for f in result.folders] == [
        ("Крипто чати", 2), ("Крипто чат 2", 2), ("Крипто чат 3", 1)
    ]  # fmt: skip
    assert all(len(f["title"]) <= 12 for f in result.folders)
    ids = [r.id for r in tg.requests if isinstance(r, UpdateDialogFilterRequest)]
    assert ids == [2, 3, 4]  # each folder gets a free id


async def test_the_folders_limit_keeps_what_was_made(db, monkeypatch) -> None:
    monkeypatch.setattr(fb, "folder_capacity", lambda premium: 2)
    account, collection = await world(db)
    result = await fb.build_folders(db, FakeTg(filters_error_from=2), account, collection, namer=namer())
    assert len(result.folders) == 1 and result.note == "FOLDERS_LIMIT"


async def test_a_folder_without_a_share_link_is_still_made(db) -> None:
    account, collection = await world(db)
    tg = FakeTg(link_error=tg_errors.RPCError(None, "CHATLISTS_TOO_MUCH", 400))
    result = await fb.build_folders(db, tg, account, collection, namer=namer())
    assert result.folders[0]["link"] is None and result.note == "NO_SHARE_LINK"


async def test_ai_down_falls_back_to_the_topic_and_missing_groups_are_counted(db) -> None:
    account, collection = await world(db, joined=3, wanted=5, topic="криптовалюта і трейдинг")
    result = await fb.build_folders(db, FakeTg(), account, collection, namer=failing_namer)
    assert result.folders[0]["title"] == "криптовалюта" and result.folders[0]["chats_count"] == 3
    assert result.missing == 2  # two groups the account is not in (a request waits for approval, or a join failed)


async def test_nothing_joined_fails_without_touching_telegram(db) -> None:
    account, collection = await world(db, joined=0)
    tg = FakeTg()
    with pytest.raises(fb.BuildFailed) as err:
        await fb.build_folders(db, tg, account, collection, namer=namer())
    assert err.value.code == "NO_CHATS_JOINED" and tg.requests == []


def test_numbered_names_stay_within_the_telegram_limit() -> None:
    assert ai.numbered_name("Крипта", 1) == "Крипта"
    assert ai.numbered_name("Криптовалюти", 2) == "Криптовалю 2"
    assert all(len(ai.numbered_name("Дуже довга назва папки", n)) <= 12 for n in range(1, 120))
    assert ai.clip_folder_name('  "Fit  ness" . ') == "Fit ness"
