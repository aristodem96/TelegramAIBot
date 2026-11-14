"""9.31e: the admin fills the catalog from a topic search and from the folders built out of it (ADR-042, ADR-031)."""

import httpx
import pytest
from sqlalchemy import select

from app.api.deps import get_redis
from app.api.queue import Queue, get_queue
from app.core import crypto
from app.core.config import get_settings
from app.db.session import get_db
from app.main import create_app
from app.models import AuditLog, CatalogEntry, DiscoveryCandidate, DiscoverySearch, GroupCollection, TgAccount
from app.models.enums import CatalogKind, CollectionStatus, DiscoveryStatus, UserRole
from app.services.billing.plans import ensure_default_plans
from app.services.billing.subscription import grant_plan

from tests.test_admin_users import auth, make  # isort: skip
from tests.test_chats_api import FakePool  # isort: skip
from tests.test_discovery_api import FakeRedis  # isort: skip


@pytest.fixture
async def world(db):
    admin = await make(db, "admin@x.io", UserRole.ADMIN)
    other_admin = await make(db, "admin2@x.io", UserRole.ADMIN)
    user = await make(db, "user@x.io")
    account = TgAccount(user_id=admin.id, tg_user_id=1, session_enc=crypto.encrypt("S"), first_name="Svc")
    db.add(account)
    await db.flush()
    search = DiscoverySearch(user_id=admin.id, account_id=account.id, topic="crypto", language="uk",
                             status=DiscoveryStatus.DONE, stage="done")  # fmt: skip
    db.add(search)
    await db.flush()
    for i, (name, kw) in enumerate(
        [("cryptochat", {}), ("newsdiscuss", {"channel_title": "Crypto News", "channel_username": "cryptonews"})],
        start=1,
    ):
        db.add(DiscoveryCandidate(search_id=search.id, tg_chat_id=-1001000000000 - i, username=name, title=f"T {name}",
                                  members_count=900 * i, relevance=80, score=70, measured=True, **kw))  # fmt: skip
    collection = GroupCollection(
        user_id=admin.id, search_id=search.id, topic="crypto", lead_account_id=account.id, account_ids=[account.id],
        chats=[], status=CollectionStatus.DONE,
        folders=[
            {"account_id": account.id, "tg_filter_id": 2, "title": "Крипта", "chats_count": 5,
             "link": "https://t.me/addlist/abc123"},
            {"account_id": account.id, "tg_filter_id": 3, "title": "Крипта 2", "link": None, "chats_count": 2},
        ],
    )  # fmt: skip
    db.add(collection)
    await db.commit()

    app = create_app()
    pool = FakePool()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_queue] = lambda: Queue(pool)
    app.dependency_overrides[get_redis] = lambda: FakeRedis()
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type("W", (), dict(c=client, admin=admin, other=other_admin, user=user, search=search, account=account,
                                 collection=collection, pool=pool, db=db))  # fmt: skip


def entry_in_catalog(chat_id=-1001000000001, link="https://t.me/+secretinvite") -> CatalogEntry:
    return CatalogEntry(kind=CatalogKind.GROUP, link=link, title="Same chat", tg_chat_id=chat_id)


async def post(w, path, body, who=None):
    return await w.c.post(f"/api/v1/admin/catalog/{path}", json=body, headers=auth(who or w.admin))


async def candidate_ids(w):
    return [c.id for c in await w.db.scalars(select(DiscoveryCandidate).order_by(DiscoveryCandidate.id))]


async def from_search(w, ids, who=None, **extra):
    return await post(w, "from-search", {"search_id": w.search.id, "candidate_ids": ids, **extra}, who)


async def test_groups_of_a_search_become_hidden_entries_that_can_be_published(world):
    w = world
    r = await from_search(w, await candidate_ids(w))
    assert r.status_code == 201, r.text
    added = {e["link"]: e for e in r.json()["added"]}
    assert set(added) == {"@cryptochat", "@newsdiscuss"} and r.json()["skipped"] == []
    chat, comments = added["@cryptochat"], added["@newsdiscuss"]
    assert (chat["kind"], chat["title"], chat["topic"], chat["members_count"], chat["published"]) == (
        "group",
        "T cryptochat",
        "crypto",
        900,
        False,
    )
    assert chat["description"] is None and chat["tags"] == []
    assert comments["description"] == "Група обговорення каналу «Crypto News»" and comments["tags"] == ["comments"]
    assert chat["needs_check"] is False and chat["checked_at"] is not None  # from the search: no check needed
    assert w.pool.jobs == []  # no link check queued
    published = await w.c.patch(f"/api/v1/admin/catalog/{chat['id']}", json={"published": True}, headers=auth(w.admin))
    assert published.status_code == 200 and published.json()["published"] is True
    entry = await w.db.scalar(select(CatalogEntry).where(CatalogEntry.link == "@cryptochat"))
    assert entry.tg_chat_id == -1001000000001 and entry.created_by == w.admin.id
    assert await w.db.scalar(select(AuditLog).where(AuditLog.action == "admin.catalog.add")) is not None


async def test_the_catalog_topic_can_differ_and_duplicates_are_skipped(world):
    w = world
    ids = await candidate_ids(w)
    first = await from_search(w, ids[:1], topic="Крипта")
    assert first.json()["added"][0]["topic"] == "Крипта"
    again = await from_search(w, ids)  # the first one is in the catalog already
    assert [e["link"] for e in again.json()["added"]] == ["@newsdiscuss"]
    assert again.json()["skipped"] == [{"raw": "@cryptochat", "reason": "EXISTS"}]
    w.db.add(
        CatalogEntry(
            kind=CatalogKind.GROUP, link="https://t.me/+secretinvite", title="Same chat", tg_chat_id=-1001000000001
        )
    )
    await w.db.commit()


async def test_a_group_known_by_its_chat_id_is_skipped_even_under_another_link(world):
    w = world
    w.db.add(
        CatalogEntry(
            kind=CatalogKind.GROUP, link="https://t.me/+secretinvite", title="Same chat", tg_chat_id=-1001000000001
        )
    )
    await w.db.commit()
    r = await from_search(w, await candidate_ids(w))
    assert [e["link"] for e in r.json()["added"]] == ["@newsdiscuss"]
    assert [s["raw"] for s in r.json()["skipped"]] == ["@cryptochat"]


async def test_only_the_admins_own_search_and_only_admins(world):
    w = world
    ids = await candidate_ids(w)
    assert (await from_search(w, ids, who=w.user)).status_code == 403
    assert (await from_search(w, ids, who=w.other)).status_code == 404  # another admin's search
    assert (await from_search(w, [999999])).json()["code"] == "CANDIDATE_NOT_FOUND"
    assert (
        await w.c.post(
            "/api/v1/admin/catalog/from-search", json={"search_id": 1, "candidate_ids": []}, headers=auth(w.admin)
        )
    ).status_code == 422


async def test_folders_of_a_collection_become_folder_entries_to_check(world):
    w = world
    r = await w.c.post(
        "/api/v1/admin/catalog/from-collection", json={"collection_id": w.collection.id}, headers=auth(w.admin)
    )
    assert r.status_code == 201, r.text
    (entry,) = r.json()["added"]  # the folder without a link is not added
    assert (entry["kind"], entry["link"], entry["title"], entry["topic"], entry["published"]) == (
        "folder", "https://t.me/addlist/abc123", "Крипта", "crypto", False,
    )  # fmt: skip
    assert [(j[0], j[1]) for j in w.pool.jobs] == [("catalog_check", ([entry["id"]],))]  # the chats are read next
    again = await w.c.post(
        "/api/v1/admin/catalog/from-collection", json={"collection_id": w.collection.id}, headers=auth(w.admin)
    )
    assert again.json()["added"] == [] and again.json()["skipped"][0]["reason"] == "EXISTS"
    assert (
        await w.c.post(
            "/api/v1/admin/catalog/from-collection", json={"collection_id": w.collection.id}, headers=auth(w.other)
        )
    ).status_code == 404


async def test_collection_without_links_is_refused(world):
    w = world
    w.collection.folders = [
        {"account_id": w.account.id, "tg_filter_id": 2, "title": "X", "link": None, "chats_count": 1}
    ]
    await w.db.commit()
    r = await w.c.post(
        "/api/v1/admin/catalog/from-collection", json={"collection_id": w.collection.id}, headers=auth(w.admin)
    )
    assert r.status_code == 409 and r.json()["code"] == "COLLECTION_NO_LINKS"


async def test_admins_search_without_the_plan_limits(world, monkeypatch):
    w = world
    monkeypatch.setattr(get_settings(), "billing_enforce", True)
    await ensure_default_plans(w.db)
    await grant_plan(w.db, w.admin.id, "start", 30)  # 5 searches a day, 30 groups, for an ordinary user
    await w.db.commit()
    limits = (await w.c.get("/api/v1/discovery/limits", headers=auth(w.admin))).json()
    assert limits["searches_per_day"] is None and limits["results_limit"] is None
    for i in range(6):
        r = await w.c.post(
            "/api/v1/discovery/searches",
            json={"topic": f"topic {i}", "account_id": w.account.id},
            headers=auth(w.admin),
        )
        assert r.status_code == 201, r.text
        for s in await w.db.scalars(select(DiscoverySearch)):
            s.status = DiscoveryStatus.DONE
        await w.db.commit()
