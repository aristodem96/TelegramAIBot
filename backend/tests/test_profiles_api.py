import json
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import select

from app.api.deps import get_throttle
from app.core import crypto
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import AiUsage, MediaFile, ProfileBatch, ProfileItem, TgAccount, User
from app.models.enums import AccountStatus, ProfileBatchStatus, ProfileItemStatus
from app.services.ai import profiles as ai_profiles
from app.services.auth import Throttle

from tests.test_ai_generator import fake_client  # isort: skip
from tests.test_auth import FakeCounter  # isort: skip


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db, monkeypatch):
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()

    def acct(user, i, **kw) -> TgAccount:
        return TgAccount(
            user_id=user.id, tg_user_id=i, session_enc=crypto.encrypt("S"), status=AccountStatus.ACTIVE, **kw
        )

    a1 = acct(a, 1, first_name="Alice", username="alice")
    a2 = acct(a, 2, first_name="Bob", is_premium=True)
    dead = acct(a, 3, first_name="Dead")
    dead.status = AccountStatus.DEAD
    b1 = acct(b, 4, first_name="Mallory")
    photo = MediaFile(user_id=a.id, kind="photo", filename="a.jpg", mime_type="image/jpeg", size=1, sha256="a",
                      storage_key="a")  # fmt: skip
    video = MediaFile(user_id=a.id, kind="video", filename="v.mp4", mime_type="video/mp4", size=1, sha256="v",
                      storage_key="v")  # fmt: skip
    foreign = MediaFile(user_id=b.id, kind="photo", filename="b.jpg", mime_type="image/jpeg", size=1, sha256="b",
                        storage_key="b")  # fmt: skip
    db.add_all([a1, a2, dead, b1, photo, video, foreign])
    await db.commit()

    app = create_app()
    counter = FakeCounter()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_throttle] = lambda: Throttle(counter)
    state = type("S", (), {"client": None})()
    monkeypatch.setattr(ai_profiles, "make_client", lambda: state.client)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type("W", (), dict(c=client, a=a, b=b, a1=a1, a2=a2, dead=dead, b1=b1, photo=photo, video=video,
                                 foreign=foreign, db=db, ai=state, counter=counter))  # fmt: skip


async def create(w, user=None, **body):
    if "account_ids" not in body:
        body["account_ids"] = [w.a1.id, w.a2.id]
    return await w.c.post("/api/v1/profiles/batches", json=body, headers=auth(user or w.a))


# --- draft ---


async def test_draft_from_templates_with_avatars(world):
    w = world
    r = await create(w, templates={"first_name": "{brand} #{n}", "bio": "From {city}"}, variables={"brand": "Acme"},
                     avatar_media_ids=[w.photo.id], note="shop")  # fmt: skip
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["status"], body["total"], body["fields"], body["can_rollback"]) == (
        "draft",
        2,
        ["first_name", "bio", "avatar"],
        False,
    )
    first, second = body["items"]
    assert (first["first_name"], second["first_name"]) == ("Acme #1", "Acme #2")
    assert first["account_name"] == "@alice · Alice" and first["bio_limit"] == 70 and second["bio_limit"] == 140
    assert first["avatar_media_id"] == w.photo.id
    assert first["problems"] == [{"field": "bio", "code": "VARIABLE", "limit": None}]  # {city} was not given
    assert body["problems_count"] == 2


async def test_draft_refuses_foreign_accounts_and_bad_avatars(world):
    w = world
    r = await create(w, account_ids=[w.a1.id, w.b1.id])
    assert (r.status_code, r.json()["code"]) == (404, "NOT_FOUND")
    for media in (w.video, w.foreign):
        r = await create(w, avatar_media_ids=[media.id])
        assert (r.status_code, r.json()["code"]) == (422, "PROFILE_BAD_AVATARS")
    await w.db.rollback()  # a request that fails is never committed (the real session is closed)
    assert await w.db.scalar(select(ProfileBatch)) is None


async def test_dead_account_is_a_problem_of_the_draft(world):
    w = world
    r = await create(w, account_ids=[w.dead.id], templates={"first_name": "X"})
    assert r.json()["items"][0]["problems"] == [{"field": "account", "code": "NOT_ACTIVE", "limit": None}]
    batch_id = r.json()["id"]
    r = await w.c.post(f"/api/v1/profiles/batches/{batch_id}/apply", headers=auth(w.a))
    assert (r.status_code, r.json()["code"]) == (422, "PROFILE_HAS_PROBLEMS")


async def test_ai_fill_on_create_and_again(world):
    w = world
    profiles = [{"first_name": "Оля", "last_name": "Бариста", "bio": "Варю каву"},
                {"first_name": "Макс", "last_name": "", "bio": "Менеджер"}]  # fmt: skip
    w.ai.client = fake_client(text=json.dumps({"profiles": profiles}))
    r = await create(w, ai={"description": "Кав'ярня, дружній тон", "language": "uk"})
    assert r.status_code == 201, r.text
    assert [i["first_name"] for i in r.json()["items"]] == ["Оля", "Макс"]
    row = await w.db.scalar(select(AiUsage).where(AiUsage.user_id == w.a.id))
    assert row.kind == "profile"
    w.ai.client = fake_client(
        text=json.dumps({"profiles": [{**p, "first_name": p["first_name"] + "2"} for p in profiles]})
    )
    r = await w.c.post(
        f"/api/v1/profiles/batches/{r.json()['id']}/ai-fill", json={"description": "x"}, headers=auth(w.a)
    )
    assert [i["first_name"] for i in r.json()["items"]] == ["Оля2", "Макс2"]


async def test_failed_ai_leaves_no_draft_and_is_rate_limited(world):
    w = world
    user_id, ids = w.a.id, [w.a1.id, w.a2.id]  # read before the rollback expires the objects
    w.ai.client = fake_client(text=json.dumps({"profiles": []}))
    r = await create(w, account_ids=ids, ai={"description": "x"})
    assert (r.status_code, r.json()["code"]) == (400, "AI_BAD_OUTPUT")
    await w.db.rollback()
    assert await w.db.scalar(select(ProfileBatch)) is None
    await w.db.refresh(w.a)
    w.counter.data[f"throttle:ai:{user_id}"] = 60
    r = await create(w, account_ids=ids, ai={"description": "x"})
    assert r.status_code == 429


async def test_edit_cells_and_delete_draft(world):
    w = world
    batch = (await create(w, templates={"first_name": "Anna"})).json()
    first = batch["items"][0]["id"]
    url = f"/api/v1/profiles/batches/{batch['id']}/items/{first}"
    r = await w.c.patch(
        url, json={"bio": "x" * 80, "username": "anna_shop", "avatar_media_id": w.photo.id}, headers=auth(w.a)
    )
    item = r.json()["items"][0]
    assert (item["bio"], item["username"], item["avatar_media_id"], item["first_name"]) == (
        "x" * 80,
        "anna_shop",
        w.photo.id,
        "Anna",
    )
    assert item["problems"] == [{"field": "bio", "code": "TOO_LONG", "limit": 70}]
    r = await w.c.patch(url, json={"bio": None, "avatar_media_id": None}, headers=auth(w.a))  # back to "keep"
    item = r.json()["items"][0]
    assert (item["bio"], item["avatar_media_id"], item["problems"]) == (None, None, [])
    r = await w.c.patch(url, json={"avatar_media_id": w.video.id}, headers=auth(w.a))
    assert r.json()["code"] == "PROFILE_BAD_AVATARS"
    assert (await w.c.patch(url.replace(str(first), "999999"), json={"bio": "x"}, headers=auth(w.a))).status_code == 404
    assert (await w.c.delete(f"/api/v1/profiles/batches/{batch['id']}", headers=auth(w.a))).status_code == 204
    assert (await w.c.get(f"/api/v1/profiles/batches/{batch['id']}", headers=auth(w.a))).status_code == 404


async def test_other_users_batches_are_invisible(world):
    w = world
    batch = (await create(w, templates={"first_name": "Anna"})).json()
    for method, path in (("get", ""), ("delete", ""), ("post", "/apply"), ("post", "/cancel"), ("post", "/rollback")):
        r = await w.c.request(method, f"/api/v1/profiles/batches/{batch['id']}{path}", headers=auth(w.b))
        assert (r.status_code, r.json()["code"]) == (404, "NOT_FOUND"), path
    r = await w.c.get("/api/v1/profiles/batches", headers=auth(w.b))
    assert r.json()["items"] == []


# --- apply, cancel, rollback ---


async def test_apply_cancel_and_history(world):
    w = world
    nothing = (await create(w)).json()
    r = await w.c.post(f"/api/v1/profiles/batches/{nothing['id']}/apply", headers=auth(w.a))
    assert (r.status_code, r.json()["code"]) == (422, "PROFILE_NOTHING_TO_APPLY")

    batch = (await create(w, templates={"first_name": "Anna {n}"})).json()
    r = await w.c.post(f"/api/v1/profiles/batches/{batch['id']}/apply", headers=auth(w.a))
    body = r.json()
    assert (body["status"], body["pending"]) == ("applying", 2)
    assert [i["status"] for i in body["items"]] == ["pending", "pending"] and body["items"][0]["scheduled_at"]
    again = await w.c.post(f"/api/v1/profiles/batches/{batch['id']}/apply", headers=auth(w.a))
    assert again.json()["code"] == "PROFILE_NOT_DRAFT"
    assert (await w.c.delete(f"/api/v1/profiles/batches/{batch['id']}", headers=auth(w.a))).status_code == 409

    # the worker changed the first account; the user stops the rest
    item = await w.db.scalar(select(ProfileItem).where(ProfileItem.batch_id == batch["id"]).order_by(ProfileItem.id))
    first = await w.db.get(TgAccount, w.a1.id)
    item.status, item.applied_at, item.old_first_name = ProfileItemStatus.DONE, datetime.now(UTC), first.first_name
    await w.db.commit()
    r = await w.c.post(f"/api/v1/profiles/batches/{batch['id']}/cancel", headers=auth(w.a))
    body = r.json()
    assert (body["status"], body["done"], body["skipped"], body["can_rollback"]) == ("done", 1, 1, True)

    r = await w.c.post(f"/api/v1/profiles/batches/{batch['id']}/rollback", headers=auth(w.a))
    assert r.status_code == 201
    revert = r.json()
    assert (revert["status"], revert["reverts_batch_id"], revert["total"], revert["items"][0]["first_name"]) == (
        "applying",
        batch["id"],
        1,
        "Alice",
    )
    again = await w.c.post(f"/api/v1/profiles/batches/{batch['id']}/rollback", headers=auth(w.a))
    assert (again.status_code, again.json()["code"]) == (409, "PROFILE_ALREADY_ROLLED_BACK")

    listing = (await w.c.get("/api/v1/profiles/batches", headers=auth(w.a))).json()
    assert [b["id"] for b in listing["items"]] == [revert["id"], batch["id"], nothing["id"]]
    original = next(b for b in listing["items"] if b["id"] == batch["id"])
    assert original["reverted_by_batch_id"] == revert["id"] and original["can_rollback"] is False
    of_alice = (await w.c.get(f"/api/v1/profiles/batches?account_id={w.a1.id}", headers=auth(w.a))).json()
    assert len(of_alice["items"]) == 3 and of_alice["total"] == 3
    assert (await w.c.get(f"/api/v1/profiles/batches?account_id={w.dead.id}", headers=auth(w.a))).json()["total"] == 0
    only_draft = (await w.c.get("/api/v1/profiles/batches?status=draft", headers=auth(w.a))).json()
    assert [b["id"] for b in only_draft["items"]] == [nothing["id"]]


async def test_cancel_and_rollback_need_the_right_state(world):
    w = world
    batch = (await create(w, templates={"first_name": "Anna"})).json()
    for path, code in (("cancel", "PROFILE_NOT_APPLYING"), ("rollback", "PROFILE_NOT_ROLLBACKABLE")):
        r = await w.c.post(f"/api/v1/profiles/batches/{batch['id']}/{path}", headers=auth(w.a))
        assert (r.status_code, r.json()["code"]) == (409, code)
    assert (await w.db.get(ProfileBatch, batch["id"])).status == ProfileBatchStatus.DRAFT
