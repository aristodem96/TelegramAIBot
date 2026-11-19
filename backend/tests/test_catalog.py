"""The catalog of groups and folders (ADR-031): admin entries, link checks, the Business-only user view, joining."""

from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl import types as tl

from app.api.deps import get_throttle
from app.api.queue import Queue, get_queue
from app.core import crypto
from app.core.config import get_settings
from app.db.session import get_db
from app.main import create_app
from app.models import AccountChat, AuditLog, CatalogEntry, Chat, JoinItem, JoinTask, TgAccount
from app.models.enums import AccountStatus, CatalogKind, ChatType, JoinItemStatus, UserRole
from app.services import catalog
from app.services.auth import Throttle
from app.services.billing.plans import ensure_default_plans, get_plan
from app.services.billing.subscription import grant_plan
from app.services.telegram.join_links import parse_link
from app.services.telegram.joiner import ChatPreview, LinkPreview, run_join_item

from tests.test_admin_users import auth, make  # isort: skip
from tests.test_auth import FakeCounter  # isort: skip
from tests.test_chats_api import FakePool  # isort: skip

NOW = datetime.now(UTC)


def entry(**kw) -> CatalogEntry:
    base = dict(kind=CatalogKind.GROUP, link="@coffee", title="Coffee lovers", topic="Food", tags=["coffee"], chats=[],
                published=True, needs_check=False, request_needed=False, members_count=500, checked_at=NOW)  # fmt: skip
    base.update(kw)
    return CatalogEntry(**base)


@pytest.fixture
async def world(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "billing_enforce", True)
    admin = await make(db, "admin@x.io", UserRole.ADMIN)
    biz = await make(db, "biz@x.io")
    pro = await make(db, "pro@x.io")
    await ensure_default_plans(db)
    await grant_plan(db, biz.id, "business", 30)
    await grant_plan(db, pro.id, "pro", 30)
    # every plan has the catalog by default (ADR-058); the owner may still close it, which is what is checked
    (await get_plan(db, "pro")).catalog = False
    accounts = [TgAccount(user_id=biz.id, tg_user_id=500 + i, session_enc=crypto.encrypt("S")) for i in range(3)]
    group_chat = Chat(tg_chat_id=-1001234, type=ChatType.SUPERGROUP, title="Coffee lovers")
    db.add_all([*accounts, group_chat])
    await db.flush()
    db.add(AccountChat(account_id=accounts[0].id, chat_id=group_chat.id, is_member=True))
    group = entry(tg_chat_id=-1001234)
    chats = [{"tg_chat_id": -1001234, "title": "Coffee lovers"}, {"tg_chat_id": -1009, "title": "BTC"}]
    folder = entry(kind=CatalogKind.FOLDER, link="https://t.me/addlist/abcd1234", title="Crypto folder",
                   topic="Crypto", tags=["btc"], members_count=None, chats=chats)  # fmt: skip
    hidden = entry(link="@secret_group", title="Hidden", published=False)
    broken = entry(link="@broken_group", title="Broken", needs_check=True, check_error="NOT_FOUND")
    db.add_all([group, folder, hidden, broken])
    await db.commit()

    app = create_app()
    pool = FakePool()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_queue] = lambda: Queue(pool)
    app.dependency_overrides[get_throttle] = lambda: Throttle(FakeCounter())
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type("W", (), dict(c=client, db=db, admin=admin, biz=biz, pro=pro, accounts=accounts, group=group,
                                 folder=folder, hidden=hidden, broken=broken, pool=pool))  # fmt: skip


# ---- users ----


async def test_catalog_is_for_business_only(world) -> None:
    r = await world.c.get("/api/v1/catalog", headers=auth(world.pro))
    assert r.status_code == 402 and r.json()["code"] == "CATALOG_LOCKED" and r.json()["params"]["plan"] == "business"
    r = await world.c.post("/api/v1/catalog/join", json={"entry_ids": [world.group.id], "account_ids": [1]},
                           headers=auth(world.pro))  # fmt: skip
    assert r.status_code == 402


async def test_user_sees_published_entries_without_links(world) -> None:
    r = await world.c.get("/api/v1/catalog", headers=auth(world.biz))
    assert r.status_code == 200, r.text
    body = r.json()
    assert [e["title"] for e in body["items"]] == ["Coffee lovers"]  # not hidden, not broken, not a folder
    assert "link" not in body["items"][0] and "@coffee" not in r.text
    assert body["items"][0]["accounts_in"] == 1 and body["accounts_total"] == 3
    assert body["topics"] == ["Crypto", "Food"]

    folders = (await world.c.get("/api/v1/catalog", params={"tab": "folders"}, headers=auth(world.biz))).json()
    assert [c["title"] for c in folders["items"][0]["chats"]] == ["Coffee lovers", "BTC"]
    assert folders["items"][0]["accounts_in"] == 0  # in one chat of two: not in the folder
    assert "addlist" not in str(folders)

    found = await world.c.get("/api/v1/catalog", params={"q": "#COFFEE"}, headers=auth(world.biz))
    assert len(found.json()["items"]) == 1
    other = await world.c.get("/api/v1/catalog", params={"topic": "Crypto"}, headers=auth(world.biz))
    assert other.json()["items"] == []


async def test_join_makes_a_join_task_that_shows_titles(world) -> None:
    ids = [a.id for a in world.accounts]
    r = await world.c.post("/api/v1/catalog/join", json={"entry_ids": [world.group.id, world.folder.id],
                                                         "account_ids": ids}, headers=auth(world.biz))  # fmt: skip
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["from_catalog"] and set(task["links"]) == {"Coffee lovers", "Crypto folder"}
    assert task["total"] == 5  # account 0 is already in the group: 3 folders + 2 groups
    items = list(await world.db.scalars(select(JoinItem).where(JoinItem.task_id == task["id"])))
    assert {i.catalog_entry_id for i in items} == {world.group.id, world.folder.id}
    assert (world.accounts[0].id, "@coffee") not in {(i.account_id, i.link) for i in items}

    listed = await world.c.get(f"/api/v1/joining/tasks/{task['id']}/items", headers=auth(world.biz))
    assert "@coffee" not in listed.text and "addlist" not in listed.text
    assert {i["link"] for i in listed.json()["items"]} == {"Coffee lovers", "Crypto folder"}
    tasks = await world.c.get("/api/v1/joining/tasks", headers=auth(world.biz))
    assert "addlist" not in tasks.text


async def test_join_refuses_unavailable_entries_and_nothing_to_do(world) -> None:
    body = {"entry_ids": [world.hidden.id], "account_ids": [world.accounts[1].id]}
    r = await world.c.post("/api/v1/catalog/join", json=body, headers=auth(world.biz))
    assert r.status_code == 422 and r.json()["code"] == "ENTRY_NOT_FOUND"
    body = {"entry_ids": [world.group.id], "account_ids": [world.accounts[0].id]}
    r = await world.c.post("/api/v1/catalog/join", json=body, headers=auth(world.biz))
    assert r.status_code == 422 and r.json()["code"] == "ALREADY_JOINED"


async def test_a_broken_link_during_a_join_flags_the_entry(world) -> None:
    task = await catalog.join_entries(world.db, world.biz.id, [world.group.id], [world.accounts[1].id])
    await world.db.commit()
    item = task.items[0]

    class Client:
        async def get_entity(self, username):
            raise tg_errors.UsernameNotOccupiedError(None)

    await run_join_item(world.db, item.id, Client())
    await world.db.refresh(world.group)
    assert item.status == JoinItemStatus.FAILED
    assert world.group.needs_check and world.group.check_error == "NOT_FOUND"


# ---- checks ----


def test_check_fills_the_entry_and_keeps_the_admins_title() -> None:
    e = entry(kind=CatalogKind.UNKNOWN, title="", tg_chat_id=None, members_count=None)
    preview = LinkPreview(parse_link("@news_ch"), title="News", members_count=900, tg_chat_id=-100555, broadcast=True)
    catalog.apply_check(e, preview, None, NOW)
    assert (e.kind, e.title, e.members_count, e.tg_chat_id, e.needs_check) == (
        CatalogKind.CHANNEL, "News", 900, -100555, False
    )  # fmt: skip
    e.title = "My title"
    catalog.apply_check(e, preview, None, NOW)
    assert e.title == "My title"

    folder = entry(kind=CatalogKind.FOLDER, link="https://t.me/addlist/abcd1234", title="")
    fp = LinkPreview(parse_link("t.me/addlist/abcd1234"), title="Folder", chats=[ChatPreview(-1001, "A", False)])
    catalog.apply_check(folder, fp, None, NOW)
    assert folder.chats == [{"tg_chat_id": -1001, "title": "A"}]

    catalog.apply_check(e, None, "INVITE_EXPIRED", NOW)
    assert e.needs_check and e.check_error == "INVITE_EXPIRED"


async def test_checkers_are_active_accounts_of_anybody(world) -> None:
    world.accounts[0].status = AccountStatus.DEAD
    await world.db.commit()
    picked = await catalog.pick_checkers(world.db, 5)
    assert {a.id for a in picked} == {world.accounts[1].id, world.accounts[2].id}


# ---- the administration ----


async def admin(world, method, path, body=None, who=None):
    return await world.c.request(method, f"/api/v1/admin/catalog{path}", json=body, headers=auth(who or world.admin))


async def test_admin_adds_links_in_bulk_and_they_are_checked(world) -> None:
    body = {"links": ["@new_group", "t.me/+AbCdEf1234", "@coffee", "not a link!", "@new_group"], "topic": " Jobs ",
            "tags": ["#Work", "work"]}  # fmt: skip
    r = await admin(world, "POST", "", body)
    assert r.status_code == 201, r.text
    out = r.json()
    assert [e["link"] for e in out["added"]] == ["@new_group", "https://t.me/+AbCdEf1234"]
    assert {(s["raw"], s["reason"]) for s in out["skipped"]} == {
        ("@coffee", "EXISTS"), ("not a link!", "INVALID_LINK"), ("@new_group", "EXISTS")
    }  # fmt: skip
    assert out["added"][0]["topic"] == "Jobs" and out["added"][0]["tags"] == ["work"]
    assert not out["added"][0]["published"]
    assert world.pool.jobs[-1][0] == "catalog_check" and len(world.pool.jobs[-1][1][0]) == 2
    assert await world.db.scalar(select(AuditLog).where(AuditLog.action == "admin.catalog.add")) is not None
    assert (await admin(world, "GET", "/topics")).json() == ["Crypto", "Food", "Jobs"]


async def test_admin_publishes_only_checked_entries(world) -> None:
    new = (await admin(world, "POST", "", {"links": ["@fresh_group"]})).json()["added"][0]
    r = await admin(world, "PATCH", f"/{new['id']}", {"published": True})
    assert r.status_code == 422 and r.json()["code"] == "ENTRY_NOT_CHECKED"
    r = await admin(world, "PATCH", f"/{world.hidden.id}", {"published": True, "description": "Nice", "tags": ["A"]})
    assert r.status_code == 200 and r.json()["published"] and r.json()["tags"] == ["a"]
    assert await world.db.scalar(select(AuditLog).where(AuditLog.action == "admin.catalog.publish")) is not None
    needs = (await admin(world, "GET", "?state=needs_check")).json()
    assert [e["title"] for e in needs] == ["Broken"]
    assert (await admin(world, "POST", "/check", {"entry_ids": [world.broken.id]})).status_code == 202
    assert world.pool.jobs[-1] == ("catalog_check", ([world.broken.id],), None, None)
    assert (await admin(world, "DELETE", f"/{world.broken.id}")).status_code == 204
    assert (await admin(world, "GET", "", who=world.biz)).status_code == 403


async def test_join_task_rows_keep_links_for_the_worker(world) -> None:
    task = await catalog.join_entries(world.db, world.biz.id, [world.group.id], [world.accounts[2].id])
    await world.db.commit()
    stored = await world.db.get(JoinTask, task.id)
    assert stored.links == ["@coffee"] and stored.hidden_links == {"@coffee": "Coffee lovers"}


# ---- checking links with service accounts ----


class CheckPool:
    """Accounts in `refuse` cannot connect; the others answer with `answers` (link -> preview | exception)."""

    def __init__(self, answers: dict, refuse: set[int] = frozenset()) -> None:
        self.answers, self.refuse, self.used = answers, refuse, []

    def client(self, account):
        pool = self

        class Use:
            async def __aenter__(self):
                pool.used.append(account.id)
                if account.id in pool.refuse:
                    raise tg_errors.AuthKeyDuplicatedError(None)
                return account.id

            async def __aexit__(self, *exc):
                return False

        return Use()


async def fake_preview(answers):
    async def preview(client, link):
        value = answers[str(link)]
        if isinstance(value, BaseException):
            raise value
        return value

    return preview


async def test_a_failing_account_hands_its_links_to_the_next(monkeypatch) -> None:
    answers = {
        "@one_group": LinkPreview(parse_link("@one_group"), title="One"),
        "@two_group": tg_errors.UsernameNotOccupiedError(None),  # the link's fault
    }
    monkeypatch.setattr(catalog, "preview_link", await fake_preview(answers))
    pool = CheckPool(answers, refuse={1})
    accounts = [TgAccount(id=1), TgAccount(id=2)]
    result = await catalog.check_links(pool, {10: "@one_group", 11: "@two_group"}, accounts, pause=0)
    assert sorted((i, p is not None, e) for i, p, e in result.done) == [(10, True, None), (11, False, "NOT_FOUND")]
    assert result.left == {} and 2 in pool.used


async def test_links_nobody_could_check_get_the_reason(monkeypatch) -> None:
    answers = {"@one_group": tg_errors.FloodWaitError(None, capture=300)}
    monkeypatch.setattr(catalog, "preview_link", await fake_preview(answers))
    result = await catalog.check_links(CheckPool(answers), {10: "@one_group"}, [TgAccount(id=1)], pause=0)
    assert result.done == [] and result.left == {10: "FLOOD_WAIT"}
    result = await catalog.check_links(CheckPool(answers, refuse={1}), {10: "@one_group"}, [TgAccount(id=1)], pause=0)
    assert result.left == {10: "SESSION_DEAD"}


async def test_a_folder_the_account_is_already_in_gets_its_own_title() -> None:
    from telethon.tl.functions.chatlists import CheckChatlistInviteRequest
    from telethon.tl.functions.messages import GetDialogFiltersRequest

    from app.services.telegram.joiner import preview_link

    chat = tl.Channel(id=5, title="BTC", photo=tl.ChatPhotoEmpty(), date=NOW, megagroup=True, access_hash=1)
    already = tl.chatlists.ChatlistInviteAlready(filter_id=3, missing_peers=[], already_peers=[tl.PeerChannel(5)],
                                                 chats=[chat], users=[])  # fmt: skip
    folder = tl.DialogFilterChatlist(id=3, title=tl.TextWithEntities("Crypto", []), pinned_peers=[], include_peers=[])
    filters = tl.messages.DialogFilters(filters=[folder])

    class Client:
        async def __call__(self, request):
            return already if isinstance(request, CheckChatlistInviteRequest) else filters

    preview = await preview_link(Client(), parse_link("t.me/addlist/abcd1234"))
    assert preview.title == "Crypto" and preview.already and [c.title for c in preview.chats] == ["BTC"]
    assert isinstance(GetDialogFiltersRequest(), GetDialogFiltersRequest)


async def test_publishing_needs_a_check_and_a_title(world) -> None:
    world.hidden.title = ""
    world.hidden.checked_at = NOW
    await world.db.commit()
    r = await admin(world, "PATCH", f"/{world.hidden.id}", {"published": True})
    assert r.status_code == 422 and r.json()["code"] == "ENTRY_NO_TITLE"
    world.broken.needs_check, world.broken.check_error = False, "NO_CHECKER"
    await world.db.commit()
    assert [e["id"] for e in (await admin(world, "GET", "?state=needs_check")).json()] == [world.broken.id]
    await admin(world, "POST", "/check", {"entry_ids": [world.broken.id]})
    await world.db.refresh(world.broken)
    assert world.broken.check_error is None and world.broken.checked_at is None
