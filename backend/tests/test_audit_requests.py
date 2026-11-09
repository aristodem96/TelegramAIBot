"""Users' changes in the panel go to the audit log (admin sees them): one entry per change, none for reads."""

# ruff: noqa: F811  (the `world` fixture of the users tests is reused by name)

from sqlalchemy import select

from app.models import AuditLog

from tests.test_admin_users import PASSWORD, auth, world  # isort: skip  # noqa: F401


async def entries(w, actor_id: int) -> list[AuditLog]:
    w.db.expire_all()
    return list(await w.db.scalars(select(AuditLog).where(AuditLog.actor_user_id == actor_id).order_by(AuditLog.id)))


async def test_a_users_changes_are_written_and_reads_are_not(world) -> None:
    c, anna = world.c, world.anna
    assert (await c.get("/api/v1/campaigns", headers=auth(anna))).status_code == 200
    r = await c.post("/api/v1/ai/templates", json={"name": "Promo", "task": "Write a promo"}, headers=auth(anna))
    assert r.status_code == 201, r.text
    template_id = r.json()["id"]
    assert (await c.patch("/api/v1/me", json={"timezone": "Europe/Kyiv"}, headers=auth(anna))).status_code == 200
    assert (await c.delete(f"/api/v1/ai/templates/{template_id}", headers=auth(anna))).status_code == 204
    assert (await c.post("/api/v1/posts/validate", json={"html": "Hi"}, headers=auth(anna))).status_code in (200, 422)
    rows = await entries(world, anna.id)
    assert [e.action for e in rows] == ["ai.create_template", "me.update_me", "ai.delete_template"]
    deleted = rows[-1]
    assert deleted.target_type == "ai" and deleted.target_id == template_id and deleted.ip
    assert deleted.data["method"] == "DELETE" and deleted.data["path"] == "/api/v1/ai/templates/{template_id}"
    assert "task" not in str(rows[0].data)  # bodies are never written


async def test_failed_requests_and_own_entries_are_not_doubled(world) -> None:
    c, anna = world.c, world.anna
    assert (await c.delete("/api/v1/ai/templates/999999", headers=auth(anna))).status_code == 404
    r = await c.post("/api/v1/campaigns", json={"name": "Autumn"}, headers=auth(anna))
    assert r.status_code == 201, r.text
    assert [e.action for e in await entries(world, anna.id)] == ["campaign.create"]  # the service's own entry only


async def test_logins_are_written_with_the_device(world) -> None:
    r = await world.c.post("/api/v1/auth/login", json={"email": "anna@x.io", "password": PASSWORD},
                           headers={"user-agent": "Firefox 140"})  # fmt: skip
    assert r.status_code == 200, r.text
    login = (await entries(world, world.anna.id))[-1]
    assert login.action == "auth.login" and login.data["agent"] == "Firefox 140"
