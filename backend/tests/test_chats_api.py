import httpx
import pytest
from sqlalchemy import select

from app.api.queue import Queue, get_queue
from app.core import crypto
from app.db.session import get_db
from app.main import create_app
from app.models import AccountChat, AccountFolder, Chat, TgAccount, User
from app.models.enums import AccountStatus, ChatType

from app.core.security import create_access_token  # isort: skip


class FakePool:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, tuple, str | None, float | None]] = []

    async def enqueue_job(self, function, *args, _job_id=None, _defer_by=None):
        self.jobs.append((function, args, _job_id, _defer_by))


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db):
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()

    def acct(user, i, **kw) -> TgAccount:
        return TgAccount(user_id=user.id, tg_user_id=i, session_enc=crypto.encrypt("S"), **kw)

    a1 = acct(a, 1, username="alice", first_name="Alice")
    a2 = acct(a, 2, username="bob", status=AccountStatus.DEAD)
    b1 = acct(b, 3, username="mallory")
    g1 = Chat(tg_chat_id=-1001, type=ChatType.SUPERGROUP, title="Crypto Chat", username="cryptochat")
    g2 = Chat(tg_chat_id=-1002, type=ChatType.SUPERGROUP, title="Silent", slowmode_seconds=30)
    ch = Chat(tg_chat_id=-1003, type=ChatType.CHANNEL, title="News", linked_chat_id=-1001)
    old = Chat(tg_chat_id=-1004, type=ChatType.GROUP, title="Old")
    db.add_all([a1, a2, b1, g1, g2, ch, old])
    await db.flush()
    link = lambda acc, chat, **kw: AccountChat(account_id=acc.id, chat_id=chat.id, **kw)  # noqa: E731
    l11 = link(a1, g1, rights={"send_text": True}, consecutive_errors=3, write_forbidden_errors=2)
    l12 = link(a1, g2, rights={"send_text": False}, is_excluded=True, excluded_reason="muted")
    l1c = link(a1, ch)
    l1_left = link(a1, old, is_member=False)
    l21 = link(a2, g1, rights={"send_text": True})
    lb = link(b1, g1)
    db.add_all([l11, l12, l1c, l1_left, l21, lb])
    await db.flush()
    db.add(AccountFolder(account_id=a1.id, tg_filter_id=2, title="Work", chat_ids=[g1.id, ch.id]))
    db.add(AccountFolder(account_id=b1.id, tg_filter_id=2, title="Secret", chat_ids=[g1.id]))
    await db.commit()

    app = create_app()
    pool = FakePool()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_queue] = lambda: Queue(pool)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type("W", (), dict(c=client, a=a, b=b, a1=a1, a2=a2, b1=b1, g1=g1, g2=g2, ch=ch, pool=pool, db=db))


async def titles(w, **params):
    r = await w.c.get("/api/v1/chats", params=params, headers=auth(w.a))
    assert r.status_code == 200, r.text
    return [(x["account_id"], x["title"]) for x in r.json()["items"]]


async def test_list_shows_only_own_member_chats_by_default(world):
    w = world
    got = await titles(w)
    assert (w.a1.id, "Crypto Chat") in got and (w.a2.id, "Crypto Chat") in got
    assert (w.a1.id, "Old") not in got  # left
    assert all(acc != w.b1.id for acc, _ in got)  # another user's account never shows
    assert (await w.c.get("/api/v1/chats")).status_code == 401


async def test_filters(world):
    w = world
    assert await titles(w, state="left") == [(w.a1.id, "Old")]
    assert await titles(w, state="excluded") == [(w.a1.id, "Silent")]
    assert await titles(w, state="problem") == [(w.a1.id, "Crypto Chat")]
    assert sorted(await titles(w, state="active")) == sorted(
        [(w.a1.id, "Crypto Chat"), (w.a2.id, "Crypto Chat"), (w.a1.id, "News")]
    )
    assert await titles(w, type="channel") == [(w.a1.id, "News")]
    assert await titles(w, account_id=w.a2.id) == [(w.a2.id, "Crypto Chat")]
    assert await titles(w, q="CRYPTOCH", account_id=w.a1.id) == [(w.a1.id, "Crypto Chat")]  # title or @username
    assert await titles(w, q="%") == []
    assert await titles(w, can_write="false") == [(w.a1.id, "Silent")]
    assert sorted(await titles(w, can_write="true")) == sorted([(w.a1.id, "Crypto Chat"), (w.a2.id, "Crypto Chat")])


async def test_folder_filter_and_folder_refs(world):
    w = world
    folders = (await w.c.get("/api/v1/chats/folders", headers=auth(w.a))).json()
    assert [(f["title"], f["chats_count"]) for f in folders] == [("Work", 2)]  # the other user's folder is not listed
    work = folders[0]["id"]
    assert sorted(await titles(w, folder_id=work)) == sorted([(w.a1.id, "Crypto Chat"), (w.a1.id, "News")])
    secret = await w.db.scalar(select(AccountFolder.id).where(AccountFolder.title == "Secret"))
    assert await titles(w, folder_id=secret) == []  # not mine: matches nothing

    items = (await w.c.get("/api/v1/chats", params={"account_id": w.a1.id}, headers=auth(w.a))).json()["items"]
    by_title = {i["title"]: i for i in items}
    assert [f["title"] for f in by_title["Crypto Chat"]["folders"]] == ["Work"]
    assert by_title["Silent"]["folders"] == []


async def test_item_fields(world):
    w = world
    items = (await w.c.get("/api/v1/chats", params={"account_id": w.a1.id}, headers=auth(w.a))).json()["items"]
    by_title = {i["title"]: i for i in items}
    crypto_chat, silent, news = by_title["Crypto Chat"], by_title["Silent"], by_title["News"]
    assert crypto_chat["is_problem"] is True and crypto_chat["write_forbidden_errors"] == 2
    assert crypto_chat["account_name"] == "@alice · Alice" and crypto_chat["can_write"] is True
    assert silent["can_write"] is False and silent["is_excluded"] and silent["excluded_reason"] == "muted"
    assert silent["is_problem"] is False and silent["slowmode_seconds"] == 30
    assert news["has_comments"] is True and news["can_write"] is None


async def test_paging(world):
    w = world
    r = await w.c.get("/api/v1/chats", params={"limit": 2, "offset": 2}, headers=auth(w.a))
    body = r.json()
    assert body["total"] == 4 and len(body["items"]) == 2 and body["offset"] == 2


async def test_exclude_and_include(world):
    w = world
    ref = {"account_id": w.a1.id, "chat_id": w.g1.id}
    r = await w.c.post(
        "/api/v1/chats/actions", json={"items": [ref], "action": "exclude", "reason": " spam "}, headers=auth(w.a)
    )
    assert r.status_code == 200 and (r.json()["done"], r.json()["skipped"]) == ([ref], [])
    link = await w.db.scalar(
        select(AccountChat).where(AccountChat.account_id == w.a1.id, AccountChat.chat_id == w.g1.id)
    )
    await w.db.refresh(link)
    assert link.is_excluded and link.excluded_reason == "spam"

    r = await w.c.post("/api/v1/chats/actions", json={"items": [ref], "action": "include"}, headers=auth(w.a))
    assert r.json()["done"] == [ref]
    await w.db.refresh(link)
    assert not link.is_excluded and link.consecutive_errors == 0 and link.excluded_reason is None


async def test_actions_skip_foreign_missing_and_left(world):
    w = world
    old = await w.db.scalar(select(Chat).where(Chat.title == "Old"))
    items = [
        {"account_id": w.b1.id, "chat_id": w.g1.id},  # someone else's account
        {"account_id": w.a1.id, "chat_id": 99999},  # no such link
        {"account_id": w.a1.id, "chat_id": old.id},  # already left
        {"account_id": w.a1.id, "chat_id": w.g2.id},
    ]
    r = await w.c.post("/api/v1/chats/actions", json={"items": items, "action": "exclude"}, headers=auth(w.a))
    body = r.json()
    assert body["done"] == [{"account_id": w.a1.id, "chat_id": w.g2.id}]
    assert [(s["chat_id"], s["code"]) for s in body["skipped"]] == [
        (w.g1.id, "NOT_FOUND"),
        (99999, "NOT_FOUND"),
        (old.id, "NOT_MEMBER"),
    ]
    link = await w.db.scalar(select(AccountChat).where(AccountChat.account_id == w.b1.id))
    await w.db.refresh(link)
    assert not link.is_excluded  # the other user's link is untouched


async def test_leave_is_queued_and_staggered(world):
    w = world
    items = [
        {"account_id": w.a1.id, "chat_id": w.g1.id},
        {"account_id": w.a1.id, "chat_id": w.g2.id},
        {"account_id": w.a2.id, "chat_id": w.g1.id},  # the account is dead
    ]
    r = await w.c.post("/api/v1/chats/actions", json={"items": items, "action": "leave"}, headers=auth(w.a))
    body = r.json()
    assert [d["chat_id"] for d in body["done"]] == [w.g1.id, w.g2.id]
    assert body["skipped"] == [{"account_id": w.a2.id, "chat_id": w.g1.id, "code": "ACCOUNT_NOT_ACTIVE"}]
    first, second = w.pool.jobs
    assert first[0] == "leave_chat" and first[1] == (w.a1.id, w.g1.id, "manual") and first[3] is None
    assert second[3] and second[3] > 0  # the second group of the same account waits


async def test_actions_validation(world):
    w = world
    r = await w.c.post("/api/v1/chats/actions", json={"items": [], "action": "leave"}, headers=auth(w.a))
    assert r.status_code == 422 and r.json()["code"] == "VALIDATION_ERROR"
    r = await w.c.post(
        "/api/v1/chats/actions", json={"items": [{"account_id": 1, "chat_id": 1}], "action": "ban"}, headers=auth(w.a)
    )
    assert r.status_code == 422


async def test_auto_leave_setting(world):
    w = world
    assert (await w.c.get("/api/v1/me", headers=auth(w.a))).json()["auto_leave_forbidden_chats"] is False
    r = await w.c.patch("/api/v1/me", json={"auto_leave_forbidden_chats": True}, headers=auth(w.a))
    assert r.status_code == 200 and r.json()["auto_leave_forbidden_chats"] is True
    await w.db.refresh(w.a)
    assert w.a.auto_leave_forbidden_chats is True
    await w.db.refresh(w.b)
    assert w.b.auto_leave_forbidden_chats is False  # per user
    r = await w.c.patch("/api/v1/me", json={}, headers=auth(w.a))
    assert r.json()["auto_leave_forbidden_chats"] is True  # nothing sent, nothing changed


async def test_timezone_setting(world):
    w = world
    r = await w.c.patch("/api/v1/me", json={"timezone": " Europe/Kyiv "}, headers=auth(w.a))
    assert r.status_code == 200 and r.json()["timezone"] == "Europe/Kyiv"
    await w.db.refresh(w.a)
    assert w.a.timezone == "Europe/Kyiv"
    await w.db.refresh(w.b)
    assert w.b.timezone != "Europe/Kyiv"  # per user
    for bad in ("Mars/Base", "../etc/passwd", "   "):
        r = await w.c.patch("/api/v1/me", json={"timezone": bad}, headers=auth(w.a))
        assert (r.status_code, r.json()["code"]) == (422, "INVALID_TIMEZONE"), bad
    assert (await w.c.get("/api/v1/me", headers=auth(w.a))).json()["timezone"] == "Europe/Kyiv"  # unchanged
    r = await w.c.patch("/api/v1/me", json={"timezone": ""}, headers=auth(w.a))
    assert r.status_code == 422  # empty is not a name


async def test_folders_list_has_chats_and_membership(world):
    w = world
    (work,) = (await w.c.get("/api/v1/chats/folders", headers=auth(w.a))).json()
    assert work["account_name"] == "@alice · Alice" and work["members_count"] == 2
    assert [(c["title"], c["is_member"]) for c in work["chats"]] == [("Crypto Chat", True), ("News", True)]


async def test_leave_regular_folder_with_groups_leaves_groups_then_deletes_folder(world):
    w = world
    folder = await w.db.scalar(select(AccountFolder).where(AccountFolder.account_id == w.a1.id))
    r = await w.c.post("/api/v1/chats/folders/leave", json={"folder_ids": [folder.id]}, headers=auth(w.a))
    assert (r.json()["done"], r.json()["skipped"]) == ([folder.id], [])
    assert len(r.json()["jobs"]) == 3  # two groups left one by one, then the folder
    *leaves, last = w.pool.jobs
    assert [(j[0], j[1]) for j in leaves] == [
        ("leave_chat", (w.a1.id, w.g1.id, "folder")),
        ("leave_chat", (w.a1.id, w.ch.id, "folder")),
    ]
    assert leaves[0][3] is None and leaves[1][3] > 0  # staggered
    assert last[0] == "leave_folder" and last[1] == (w.a1.id, folder.id, True)
    assert last[3] > leaves[1][3]  # the folder goes after its groups


async def test_leave_folder_only_and_shared_folder_are_one_job(world):
    w = world
    regular = await w.db.scalar(select(AccountFolder).where(AccountFolder.account_id == w.a1.id))
    shared = AccountFolder(account_id=w.a1.id, tg_filter_id=5, title="Shared", is_chatlist=True, chat_ids=[w.g2.id])
    w.db.add(shared)
    await w.db.commit()
    body = {"folder_ids": [regular.id, shared.id], "leave_chats": False}
    r = await w.c.post("/api/v1/chats/folders/leave", json=body, headers=auth(w.a))
    assert r.json()["done"] == [regular.id, shared.id]
    assert [(j[0], j[1]) for j in w.pool.jobs] == [
        ("leave_folder", (w.a1.id, regular.id, False)),
        ("leave_folder", (w.a1.id, shared.id, False)),
    ]
    w.pool.jobs.clear()
    await w.c.post("/api/v1/chats/folders/leave", json={"folder_ids": [shared.id]}, headers=auth(w.a))
    assert [(j[0], j[1]) for j in w.pool.jobs] == [("leave_folder", (w.a1.id, shared.id, True))]  # no per-group jobs


async def test_leave_folder_of_other_user_or_dead_account_is_skipped(world):
    w = world
    theirs = await w.db.scalar(select(AccountFolder).where(AccountFolder.account_id == w.b1.id))
    dead = AccountFolder(account_id=w.a2.id, tg_filter_id=7, title="Dead", chat_ids=[])
    w.db.add(dead)
    await w.db.commit()
    r = await w.c.post("/api/v1/chats/folders/leave", json={"folder_ids": [theirs.id, dead.id]}, headers=auth(w.a))
    assert r.json() == {
        "done": [],
        "skipped": [
            {"folder_id": theirs.id, "code": "NOT_FOUND"},
            {"folder_id": dead.id, "code": "ACCOUNT_NOT_ACTIVE"},
        ],
        "jobs": [],
    }
    assert w.pool.jobs == []


async def test_groups_are_left_slowly_with_random_pauses_and_a_big_shared_folder_goes_group_by_group(world):
    from app.api.v1.chats import LARGE_FOLDER, LEAVE_PAUSE
    from app.models import AccountChat, Chat
    from app.models.enums import ChatType

    w = world
    chats = [
        Chat(tg_chat_id=-1008000000000 - i, type=ChatType.SUPERGROUP, title=f"Big {i}") for i in range(LARGE_FOLDER + 2)
    ]
    w.db.add_all(chats)
    await w.db.flush()
    w.db.add_all([AccountChat(account_id=w.a1.id, chat_id=c.id, is_member=True) for c in chats])
    big = AccountFolder(
        account_id=w.a1.id, tg_filter_id=9, title="Big", is_chatlist=True, chat_ids=[c.id for c in chats]
    )
    w.db.add(big)
    await w.db.commit()
    r = await w.c.post("/api/v1/chats/folders/leave", json={"folder_ids": [big.id]}, headers=auth(w.a))
    assert r.json()["done"] == [big.id]
    *leaves, last = w.pool.jobs
    assert [j[0] for j in leaves] == ["leave_chat"] * len(chats)  # not one request for all of them at once
    delays = [j[3] or 0 for j in leaves]
    assert delays[0] == 0 and delays == sorted(delays)
    gaps = [b - a for a, b in zip(delays, delays[1:], strict=False)]
    assert (
        all(LEAVE_PAUSE[0] <= g <= LEAVE_PAUSE[1] for g in gaps) and len(set(gaps)) > 1
    )  # spaced, and not mechanically
    assert last[0] == "leave_folder" and last[1] == (
        w.a1.id,
        big.id,
        False,
    )  # only the folder is left: the groups are gone
    assert last[3] > delays[-1]


async def test_a_shared_folder_update_reaches_the_other_accounts(world):
    """Chats added to a shared folder: the owner refreshes the links, every other account with it joins the new ones
    (owner, 2026-11-22: "I added chats on one account, the others do not see them")."""
    w = world
    a3 = TgAccount(user_id=w.a.id, tg_user_id=9, session_enc="x", username="carol")
    w.db.add(a3)
    await w.db.flush()
    owner = AccountFolder(account_id=w.a1.id, tg_filter_id=7, title="Leads", is_chatlist=True, chat_ids=[w.g1.id],
                          invite_links=["https://t.me/addlist/abc"])  # fmt: skip
    theirs = AccountFolder(account_id=a3.id, tg_filter_id=3, title="Leads", is_chatlist=True, chat_ids=[w.g1.id])
    w.db.add_all([owner, theirs])
    await w.db.commit()
    folders = (await w.c.get("/api/v1/chats/folders", headers=auth(w.a))).json()
    leads = next(f for f in folders if f["id"] == owner.id)
    assert leads["invite_links"] == ["https://t.me/addlist/abc"] and leads["shared_accounts"] == 1
    r = await w.c.post(f"/api/v1/chats/folders/{owner.id}/share-update", headers=auth(w.a))
    assert r.status_code == 200 and r.json()["accounts"] == 1 and len(r.json()["jobs"]) == 2
    first, second = w.pool.jobs[-2:]
    assert first[0] == "folder_share_owner" and first[1] == (w.a1.id, owner.id)
    assert second[0] == "folder_share_pull" and second[1] == (a3.id, theirs.id) and second[3] >= 60  # after the owner
    no_link = await w.c.post(f"/api/v1/chats/folders/{theirs.id}/share-update", headers=auth(w.a))
    assert (no_link.status_code, no_link.json()["code"]) == (409, "NO_FOLDER_LINK")
