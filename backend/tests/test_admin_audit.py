from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import AuditLog, User
from app.models.enums import UserRole

NOW = datetime(2026, 3, 10, 12, tzinfo=UTC)


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db):
    user = User(email="user@x.io", role=UserRole.USER)
    admin = User(email="admin@x.io", role=UserRole.ADMIN)
    owner = User(email="owner@x.io", role=UserRole.OWNER)
    tg_user = User(tg_user_id=555, username="tg_anna", role=UserRole.USER)  # registered through Telegram: no e-mail
    db.add_all([user, admin, owner, tg_user])
    await db.flush()

    def entry(actor, action, minutes, **kw):
        db.add(AuditLog(actor_user_id=actor.id if actor else None, action=action,
                        created_at=NOW - timedelta(minutes=minutes), **kw))  # fmt: skip

    entry(user, "account.connect", 50, target_type="tg_account", target_id=7, data={"source": "import"})
    entry(admin, "admin.user.block", 30, target_type="user", target_id=user.id, data={"reason": "spam"}, ip="10.0.0.1")
    entry(owner, "admin.plan.update", 20, target_type="plan", target_id=2)
    entry(None, "payment.paid", 10, target_type="payment", target_id=5)  # an actor that was deleted later
    await db.commit()

    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type("W", (), dict(c=client, user=user, admin=admin, owner=owner, tg_user=tg_user))


async def test_only_admins_and_owners_get_in(world):
    w = world
    assert (await w.c.get("/api/v1/admin/audit")).status_code == 401
    forbidden = await w.c.get("/api/v1/admin/audit", headers=auth(w.user))
    assert forbidden.status_code == 403 and forbidden.json()["code"] == "FORBIDDEN"
    for who in (w.admin, w.owner):
        assert (await w.c.get("/api/v1/admin/audit", headers=auth(who))).status_code == 200
    assert (await w.c.get("/api/v1/admin/audit/actions", headers=auth(w.user))).status_code == 403


async def test_log_is_listed_newest_first_with_actor_and_details(world):
    w = world
    page = (await w.c.get("/api/v1/admin/audit", headers=auth(w.admin))).json()
    assert page["total"] == 4
    assert [e["action"] for e in page["items"]] == [
        "payment.paid",
        "admin.plan.update",
        "admin.user.block",
        "account.connect",
    ]
    block = page["items"][2]
    assert (block["actor_email"], block["target_type"], block["target_id"]) == ("admin@x.io", "user", w.user.id)
    assert block["data"] == {"reason": "spam"} and block["ip"] == "10.0.0.1"
    assert page["items"][0]["actor_id"] is None and page["items"][0]["actor_email"] is None


async def test_filters(world):
    w = world

    async def actions(**params):
        r = await w.c.get("/api/v1/admin/audit", params=params, headers=auth(w.admin))
        assert r.status_code == 200, r.text
        return [e["action"] for e in r.json()["items"]]

    assert await actions(admin_only=True) == ["admin.plan.update", "admin.user.block"]
    assert await actions(actor_id=w.user.id) == ["account.connect"]
    assert await actions(action="payment.paid") == ["payment.paid"]
    assert await actions(target_type="user", target_id=w.user.id) == ["admin.user.block"]
    assert await actions(q="owner@") == ["admin.plan.update"]  # the actor's e-mail
    assert await actions(q="block") == ["admin.user.block"]  # a part of the action
    assert await actions(q="100%") == []  # wildcards are not interpreted
    assert await actions(
        date_from=(NOW - timedelta(minutes=35)).isoformat(), date_to=(NOW - timedelta(minutes=15)).isoformat()
    ) == [
        "admin.plan.update",
        "admin.user.block",
    ]


async def test_paging_and_action_names(world):
    w = world
    page = (await w.c.get("/api/v1/admin/audit", params={"limit": 2, "offset": 1}, headers=auth(w.owner))).json()
    assert (page["total"], page["limit"], page["offset"]) == (4, 2, 1)
    assert [e["action"] for e in page["items"]] == ["admin.plan.update", "admin.user.block"]
    names = (await w.c.get("/api/v1/admin/audit/actions", headers=auth(w.owner))).json()
    assert names == ["account.connect", "admin.plan.update", "admin.user.block", "payment.paid"]


async def test_the_api_has_no_way_to_change_the_log(world):
    w = world
    for method in ("post", "put", "patch", "delete"):
        r = await getattr(w.c, method)("/api/v1/admin/audit", headers=auth(w.owner))
        assert r.status_code == 405


async def test_a_user_without_e_mail_is_shown_found_and_filtered(world):
    """Users registered through Telegram have no e-mail: the owner still sees who they are and can filter by them."""
    w = world
    r = await w.c.post("/api/v1/ai/templates", json={"name": "T", "task": "Write"}, headers=auth(w.tg_user))
    assert r.status_code == 201, r.text

    async def items(**params):
        r = await w.c.get("/api/v1/admin/audit", params=params, headers=auth(w.owner))
        assert r.status_code == 200, r.text
        return r.json()["items"]

    mine = await items(actor_id=w.tg_user.id)
    assert [(e["action"], e["actor_email"], e["actor_username"]) for e in mine] == [
        ("ai.create_template", None, "tg_anna")
    ]
    assert [e["action"] for e in await items(q="@tg_ann")] == ["ai.create_template"]  # by username
    assert [e["action"] for e in await items(q=f"#{w.tg_user.id}")] == ["ai.create_template"]  # by id

    actors = (await w.c.get("/api/v1/admin/audit/actors", headers=auth(w.owner))).json()
    assert actors[0] == {
        "id": w.tg_user.id, "email": None, "username": "tg_anna", "entries": 1, "last_at": actors[0]["last_at"],
    }  # fmt: skip
    assert {a["email"] for a in actors[1:]} == {"user@x.io", "admin@x.io", "owner@x.io"}
    assert (await w.c.get("/api/v1/admin/audit/actors", headers=auth(w.user))).status_code == 403

    card = (await w.c.get(f"/api/v1/admin/users/{w.tg_user.id}", headers=auth(w.owner))).json()
    assert [(e["action"], e["actor_username"]) for e in card["audit"]] == [("ai.create_template", "tg_anna")]
