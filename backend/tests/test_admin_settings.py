import contextlib
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import AuditLog, Campaign, Post, Publication, User
from app.models.enums import CampaignAiMode, CampaignStatus, PublicationStatus, ScheduleType, UserRole
from app.services.billing.limits import MAINTENANCE, send_gate
from app.services.billing.plans import ensure_default_plans, get_plan
from app.services.billing.subscription import grant_plan
from app.services.posting.planner import plan_campaign
from app.services.settings import MAINTENANCE as SETTING
from app.services.settings import maintenance_on, set_setting
from app.services.telegram.publisher import Publisher
from app.workers import tg_worker

from tests.test_planner import seed  # isort: skip

NOW = datetime.now(UTC)


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db):
    owner = User(email="owner@x.io", role=UserRole.OWNER)
    admin = User(email="admin@x.io", role=UserRole.ADMIN)
    user = User(email="user@x.io", role=UserRole.USER)
    db.add_all([owner, admin, user])
    await db.flush()
    await ensure_default_plans(db)
    await grant_plan(db, user.id, "pro", 30)
    await grant_plan(db, admin.id, "pro", 30)
    await db.commit()
    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type("W", (), dict(c=client, db=db, owner=owner, admin=admin, user=user))


async def call(w, method, path, body=None, who=None):
    return await w.c.request(method, f"/api/v1{path}", json=body, headers=auth(who or w.owner))


def text(**kw):
    return {"uk": "", "en": "", "ru": ""} | kw


# ---- announcement and maintenance settings ----


async def test_everyone_sees_only_what_is_switched_on(world):
    w = world
    assert (await w.c.get("/api/v1/service/status")).status_code == 401
    status = (await call(w, "GET", "/service/status", who=w.user)).json()
    assert status == {"announcement": None, "maintenance": None}

    r = await call(
        w,
        "PUT",
        "/admin/settings/announcement",
        {"enabled": True, "level": "warning", "text": text(uk="Нова ціна", en="New price")},
    )
    assert r.status_code == 200, r.text
    status = (await call(w, "GET", "/service/status", who=w.user)).json()
    assert status["announcement"] == {"enabled": True, "level": "warning", "text": text(uk="Нова ціна", en="New price")}
    assert status["maintenance"] is None

    await call(w, "PUT", "/admin/settings/announcement", {"enabled": False, "text": text(uk="Нова ціна")})
    assert (await call(w, "GET", "/service/status", who=w.user)).json()[
        "announcement"
    ] is None  # off, text is kept for later
    saved = (await call(w, "GET", "/admin/settings", who=w.admin)).json()
    assert saved["announcement"]["text"]["uk"] == "Нова ціна" and saved["announcement"]["enabled"] is False


async def test_only_the_owner_changes_settings(world):
    w = world
    assert (await call(w, "GET", "/admin/settings", who=w.admin)).status_code == 200  # admins may look
    body = {"enabled": True, "text": text(uk="x")}
    for who in (w.admin, w.user):
        assert (await call(w, "PUT", "/admin/settings/announcement", body, who=who)).status_code == 403
        assert (await call(w, "PUT", "/admin/settings/maintenance", body, who=who)).status_code == 403
    assert (await call(w, "GET", "/admin/settings", who=w.user)).status_code == 403


async def test_an_announcement_needs_text(world):
    w = world
    r = await call(w, "PUT", "/admin/settings/announcement", {"enabled": True, "text": text(uk="   ")})
    assert (r.status_code, r.json()["code"]) == (422, "ANNOUNCEMENT_EMPTY")
    assert (
        await call(w, "PUT", "/admin/settings/announcement", {"enabled": True, "level": "red", "text": text(uk="x")})
    ).status_code == 422


async def test_changes_are_audited_without_the_texts(world):
    w = world
    await call(w, "PUT", "/admin/settings/maintenance", {"enabled": True, "text": text(uk="Технічні роботи")})
    await call(w, "PUT", "/admin/settings/announcement", {"enabled": True, "text": text(en="Secret text")})
    entries = list(
        await w.db.scalars(select(AuditLog).where(AuditLog.action.like("admin.settings.%")).order_by(AuditLog.id))
    )
    assert [e.action for e in entries] == ["admin.settings.maintenance", "admin.settings.announcement"]
    assert (
        entries[0].data == {"enabled": True, "was_enabled": False}
        and entries[0].actor_user_id == w.owner.id
        and entries[0].ip
    )
    assert "Secret" not in str([e.data for e in entries])


# ---- plans ----


async def test_plans_list_shows_the_users_on_each(world):
    w = world
    plans = {p["code"]: p for p in (await call(w, "GET", "/admin/plans", who=w.admin)).json()}
    assert list(plans) == ["start", "pro", "business"]
    assert plans["pro"]["users"] == 2 and plans["start"]["users"] == 0
    assert plans["business"]["max_active_campaigns"] is None and plans["pro"]["is_active"] is True


async def test_owner_changes_prices_and_limits(world):
    w = world
    r = await call(
        w,
        "PUT",
        "/admin/plans/pro",
        {"price_usdt": 45, "max_accounts": 20, "max_active_campaigns": None, "name": "Pro+"},
    )
    assert r.status_code == 200, r.text
    pro = {p["code"]: p for p in r.json()}["pro"]
    assert (pro["price_usdt"], pro["max_accounts"], pro["max_active_campaigns"], pro["name"]) == (
        45.0,
        20,
        None,
        "Pro+",
    )
    assert pro["max_publications_per_day"] == 2000 and pro["analytics"] == "full"  # left out: unchanged
    plan = await get_plan(w.db, "pro")
    await w.db.refresh(plan)
    assert float(plan.price_usdt) == 45.0
    entry = await w.db.scalar(select(AuditLog).where(AuditLog.action == "admin.plan.update"))
    assert entry.data["code"] == "pro"
    assert entry.data["old"] == {"price_usdt": 39.0, "max_accounts": 15, "max_active_campaigns": 20, "name": "Pro"}
    assert entry.data["new"] == {"price_usdt": 45.0, "max_accounts": 20, "max_active_campaigns": None, "name": "Pro+"}

    await call(w, "PUT", "/admin/plans/pro", {"price_usdt": 45})  # nothing changes: nothing is logged
    assert len(list(await w.db.scalars(select(AuditLog).where(AuditLog.action == "admin.plan.update")))) == 1
    r = await call(w, "PUT", "/admin/plans/pro", {"is_active": False, "analytics": "basic"})
    pro = {p["code"]: p for p in r.json()}["pro"]
    assert (pro["is_active"], pro["analytics"]) == (False, "basic")


async def test_limits_apply_to_current_users_at_once(world):
    w = world
    from app.models.enums import LimitKind
    from app.services.billing.subscription import get_entitlement

    assert (await get_entitlement(w.db, w.user.id)).limit(LimitKind.ACCOUNTS) == 15
    await call(w, "PUT", "/admin/plans/pro", {"max_accounts": 4})
    assert (await get_entitlement(w.db, w.user.id)).limit(LimitKind.ACCOUNTS) == 4


@pytest.mark.parametrize(
    "body",
    [
        {"price_usdt": 0},
        {"price_usdt": -5},
        {"max_accounts": -1},
        {"period_days": 0},
        {"analytics": "ultra"},
        {"name": ""},
    ],
)
async def test_nonsense_plan_values_are_refused(world, body):
    w = world
    assert (await call(w, "PUT", "/admin/plans/pro", body)).status_code == 422


async def test_plan_rights_and_unknown_plan(world):
    w = world
    assert (await call(w, "PUT", "/admin/plans/pro", {"price_usdt": 1}, who=w.admin)).status_code == 403
    assert (await call(w, "PUT", "/admin/plans/gold", {"price_usdt": 1})).status_code == 404
    assert (await call(w, "GET", "/admin/plans", who=w.user)).status_code == 403


# ---- what maintenance does to sending ----


async def switch(db, enabled: bool):
    await set_setting(db, SETTING, {"enabled": enabled, "text": text()}, None)
    await db.commit()


async def test_planner_skips_the_run_but_moves_the_schedule(db):
    camp, _, _, (p1, _) = await seed(db)
    await plan_campaign(db, camp, NOW, maintenance=True)
    assert list(await db.scalars(select(Publication))) == []  # nothing planned
    assert camp.last_run_result["created"] == 0
    assert camp.last_run_result["skipped"] == [{"chat_id": 0, "reason": "MAINTENANCE"}]
    assert camp.next_run_at is not None and camp.next_run_at > NOW  # the missed run is not made up
    assert camp.status == CampaignStatus.ACTIVE
    await plan_campaign(db, camp, camp.next_run_at, maintenance=False)  # afterwards it works again
    assert len(list(await db.scalars(select(Publication)))) > 0


async def test_an_ai_campaign_does_not_use_up_a_post_during_maintenance(db):
    camp, *_ = await seed(db)
    camp.ai_mode = CampaignAiMode.AUTO
    await db.commit()
    await plan_campaign(db, camp, NOW, maintenance=True)
    assert camp.last_run_result["skipped"] == [{"chat_id": 0, "reason": "MAINTENANCE"}]  # not "AI post not ready"
    assert list(await db.scalars(select(Post).where(Post.used_at.is_not(None)))) == []


async def test_send_gate_delays_while_maintenance_is_on(db):
    camp, *_ = await seed(db)
    assert await send_gate(db, camp.user_id, NOW) is None
    await switch(db, True)
    gate = await send_gate(db, camp.user_id, NOW)
    assert gate and gate.code == MAINTENANCE and gate.retry_at == NOW + timedelta(minutes=5)
    await switch(db, False)
    assert await send_gate(db, camp.user_id, NOW) is None


async def test_planned_sends_wait_during_maintenance(db):
    camp, (a1, _), (g, _), (p1, _) = await seed(db)
    pub = Publication(user_id=camp.user_id, account_id=a1.id, chat_id=g.id, post_id=p1.id, campaign_id=camp.id,
                      status=PublicationStatus.PENDING, scheduled_at=NOW)  # fmt: skip
    db.add(pub)
    await db.commit()
    await switch(db, True)
    outcome = await Publisher(db).publish(pub.id)  # never reaches Telegram
    assert (outcome.status, outcome.code) == (PublicationStatus.RETRY, "MAINTENANCE")
    await db.refresh(pub)
    assert pub.status == PublicationStatus.RETRY and pub.scheduled_at > NOW


class FakeRedis:
    def __init__(self):
        self.jobs: list[str] = []

    async def enqueue_job(self, name, *args, **kw):
        self.jobs.append(name)
        return object()


async def test_the_worker_tick_plans_nothing_and_keeps_one_time_runs(db, monkeypatch):
    camp, *_ = await seed(db)
    camp.next_run_at = datetime.now(UTC) - timedelta(minutes=1)
    due = datetime.now(UTC) - timedelta(minutes=1)
    once = Campaign(user_id=camp.user_id, name="once", status=CampaignStatus.ACTIVE, schedule_type=ScheduleType.ONCE,
                    run_at=due, next_run_at=due)  # fmt: skip
    db.add(once)
    await db.commit()
    once_run = once.next_run_at

    @contextlib.asynccontextmanager
    async def factory():
        yield db

    monkeypatch.setattr(tg_worker, "SessionFactory", factory)
    await switch(db, True)
    redis = FakeRedis()
    result = await tg_worker.tick({"redis": redis})
    assert result["planned"] == 0 and result["interactions"] == 0
    await db.refresh(camp)
    await db.refresh(once)
    assert camp.next_run_at > datetime.now(UTC)  # the interval campaign moved on without a run
    assert once.next_run_at == once_run and once.status == CampaignStatus.ACTIVE  # the one-time run waits
    assert await maintenance_on(db) is True

    await switch(db, False)
    result = await tg_worker.tick({"redis": redis})
    await db.refresh(once)
    assert once.status == CampaignStatus.FINISHED and once.last_run_at is not None  # it ran once maintenance was over


async def test_owner_changes_account_limits_without_a_restart(world):
    """Owner decision 2026-11-10: interaction and auto-reply limits are edited in the admin area over the `.env`
    defaults; `null` returns a field to its default; the scheduler and the group page use them at once."""
    from app.services.settings import account_limits

    w = world
    view = (await call(w, "GET", "/admin/settings", who=w.admin)).json()["limits"]
    assert view["values"]["interaction_max_new_dialogs_per_day"] == 5 and view["overridden"] == []
    assert view["defaults"]["auto_reply_max_per_hour"] == 20
    body = {"interaction_max_new_dialogs_per_day": 8, "auto_reply_max_per_day": 50}
    assert (await call(w, "PUT", "/admin/settings/limits", body, who=w.admin)).status_code == 403  # admins only look
    saved = (await call(w, "PUT", "/admin/settings/limits", body)).json()["limits"]
    assert (
        saved["values"]["interaction_max_new_dialogs_per_day"] == 8 and saved["values"]["auto_reply_max_per_day"] == 50
    )
    assert saved["overridden"] == ["auto_reply_max_per_day", "interaction_max_new_dialogs_per_day"]
    assert (await account_limits(w.db))["interaction_max_new_dialogs_per_day"] == 8  # used by the scheduler

    back = (await call(w, "PUT", "/admin/settings/limits", {"auto_reply_max_per_day": None})).json()["limits"]
    assert back["values"]["auto_reply_max_per_day"] == 100 and back["overridden"] == [
        "interaction_max_new_dialogs_per_day"
    ]
    bad = await call(w, "PUT", "/admin/settings/limits", {"interaction_max_active_dialogs": 0})
    assert bad.status_code == 422  # 0 active dialogs would stop every dialog
    entry = (await w.db.scalars(select(AuditLog).where(AuditLog.action == "admin.settings.limits"))).first()
    assert entry.data["changes"]["interaction_max_new_dialogs_per_day"] == [5, 8]
