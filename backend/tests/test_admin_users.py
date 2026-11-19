from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.api.deps import get_throttle
from app.core import crypto
from app.core.config import get_settings
from app.core.security import create_access_token, hash_password
from app.db.session import get_db
from app.main import create_app
from app.models import (
    AuditLog,
    Campaign,
    Chat,
    InteractionGroup,
    Post,
    Publication,
    RefreshToken,
    Subscription,
    TgAccount,
    User,
)
from app.models.enums import (
    CampaignStatus,
    ChatType,
    InteractionGroupStatus,
    InteractionIntensity,
    LimitKind,
    PublicationStatus,
    UserRole,
    UserStatus,
)
from app.services.auth import AuthError, Throttle, authenticate
from app.services.billing.limits import FeatureRestricted, PlanLimitError, check_limit
from app.services.billing.subscription import get_entitlement, grant_plan, grant_trial

from tests.test_auth import FakeCounter  # isort: skip

NOW = datetime.now(UTC)
PASSWORD = "Old-password-1"


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


async def make(db, email, role=UserRole.USER, **kw) -> User:
    user = User(email=email, role=role, password_hash=hash_password(PASSWORD), **kw)
    db.add(user)
    await db.flush()
    return user


@pytest.fixture
async def world(db):
    owner = await make(db, "owner@x.io", UserRole.OWNER)
    admin = await make(db, "admin@x.io", UserRole.ADMIN)
    anna = await make(db, "anna@x.io", username="anna_pro", last_login_at=NOW - timedelta(hours=2))
    bob = await make(db, "bob@x.io", created_at=NOW - timedelta(days=40))
    carl = await make(db, "carl@x.io", status=UserStatus.BLOCKED, blocked_reason="spam")
    await grant_trial(db, anna.id)
    await grant_plan(db, bob.id, "pro", 30)
    await grant_plan(db, carl.id, "start", 5)
    (await db.scalar(select(Subscription).where(Subscription.user_id == carl.id))).active_until = NOW - timedelta(
        days=9
    )

    accounts = [TgAccount(user_id=anna.id, tg_user_id=10 + i, session_enc=crypto.encrypt("S")) for i in range(2)]
    accounts.append(TgAccount(user_id=bob.id, tg_user_id=20, session_enc=crypto.encrypt("S")))
    chat = Chat(tg_chat_id=-1001, type=ChatType.SUPERGROUP, title="G")
    post = Post(user_id=anna.id, text="x")
    db.add_all([*accounts, chat, post])
    await db.flush()
    camp = Campaign(user_id=anna.id, name="Spring", status=CampaignStatus.ACTIVE)
    group = InteractionGroup(user_id=anna.id, name="g", status=InteractionGroupStatus.ACTIVE,
                             intensity=InteractionIntensity.MEDIUM, active_from_hour=9, active_to_hour=23,
                             timezone="UTC")  # fmt: skip
    db.add_all([camp, group])
    await db.flush()
    for status, n in ((PublicationStatus.SENT, 3), (PublicationStatus.FAILED, 1)):
        for i in range(n):
            when = NOW - timedelta(days=1, hours=i)
            db.add(Publication(user_id=anna.id, account_id=accounts[0].id, chat_id=chat.id, post_id=post.id,
                               campaign_id=camp.id, status=status, scheduled_at=when))  # fmt: skip
    queued = Publication(user_id=anna.id, account_id=accounts[0].id, chat_id=chat.id, post_id=post.id,
                         campaign_id=camp.id, status=PublicationStatus.PENDING, scheduled_at=NOW)  # fmt: skip
    db.add(queued)
    db.add(RefreshToken(user_id=anna.id, token_hash="t1", family_id="f", expires_at=NOW + timedelta(days=5)))
    await db.commit()

    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_throttle] = lambda: Throttle(FakeCounter())
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type("W", (), dict(c=client, db=db, owner=owner, admin=admin, anna=anna, bob=bob, carl=carl,
                                 camp=camp, group=group, queued=queued))  # fmt: skip


async def get(w, path, who=None, **params):
    return await w.c.get(f"/api/v1/admin{path}", params=params, headers=auth(who or w.admin))


async def send(w, method, path, body=None, who=None):
    return await w.c.request(method, f"/api/v1/admin{path}", json=body, headers=auth(who or w.admin))


async def last_audit(db, action):
    return await db.scalar(select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.id.desc()))


# ---- access ----


async def test_ordinary_users_and_anonymous_are_refused(world):
    w = world
    assert (await w.c.get("/api/v1/admin/users")).status_code == 401
    assert (await get(w, "/users", who=w.anna)).status_code == 403
    assert (await send(w, "POST", f"/users/{w.bob.id}/block", {"reason": "x"}, who=w.anna)).status_code == 403
    assert (await get(w, "/users/999999")).status_code == 404


# ---- list ----


async def test_list_shows_plan_state_and_activity(world):
    w = world
    r = await get(w, "/users", q="anna")
    assert r.status_code == 200, r.text
    page = r.json()
    assert page["total"] == 1
    anna = page["items"][0]
    assert (anna["plan_code"], anna["plan_state"], anna["accounts"], anna["active_campaigns"]) == (
        "pro",  # the trial has Pro limits (ADR-058)
        "trial",
        2,
        1,
    )
    assert (anna["sent_7d"], anna["failed_7d"]) == (3, 1)
    assert anna["has_note"] is False and anna["restricted"] is False and anna["role"] == "user"


async def ids(w, **params) -> list[int]:
    r = await get(w, "/users", **params)
    assert r.status_code == 200, r.text
    return [u["id"] for u in r.json()["items"]]


async def test_list_filters(world):
    w = world
    assert await ids(w, q="anna_pro") == [w.anna.id]  # username
    assert await ids(w, q=str(w.bob.id)) == [w.bob.id]  # id
    assert await ids(w, q="100%") == []  # wildcards are not interpreted
    assert set(await ids(w, role="admin")) == {w.admin.id}
    assert await ids(w, status="blocked") == [w.carl.id]
    assert set(await ids(w, plan="pro")) == {w.bob.id, w.anna.id}  # anna's trial is on Pro (ADR-058)
    assert await ids(w, plan="start") == [w.carl.id]
    assert await ids(w, plan_state="trial") == [w.anna.id]
    assert await ids(w, plan_state="active") == [w.bob.id]
    assert set(await ids(w, plan_state="expired")) == {w.carl.id, w.owner.id, w.admin.id}  # no subscription = expired
    assert await ids(w, active_days=7) == [w.anna.id]
    assert set(await ids(w, min_accounts=1)) == {w.anna.id, w.bob.id}
    assert await ids(w, min_accounts=2) == [w.anna.id]
    assert await ids(w, registered_to=(NOW - timedelta(days=30)).isoformat()) == [w.bob.id]
    assert await ids(w, registered_from=(NOW - timedelta(days=30)).isoformat(), q="@x.io", role="user") == [
        w.carl.id,
        w.anna.id,
    ]


async def test_list_sorting_and_paging(world):
    w = world
    assert (await ids(w, sort="email"))[:2] == [w.admin.id, w.anna.id]
    assert (await ids(w, sort="-last_login_at"))[0] == w.anna.id
    page = (await get(w, "/users", limit=2, offset=2, sort="id")).json()
    assert (page["total"], len(page["items"]), page["items"][0]["id"]) == (5, 2, w.anna.id)
    assert (await get(w, "/users", sort="password")).status_code == 422


# ---- card ----


async def test_card_has_everything_an_admin_needs(world):
    w = world
    await send(w, "PUT", f"/users/{w.anna.id}/note", {"note": "  asked for a refund  "})
    r = await get(w, f"/users/{w.anna.id}")
    assert r.status_code == 200
    card = r.json()
    assert card["admin_note"] == "asked for a refund" and card["has_note"] is True and card["timezone"] == "UTC"
    assert card["subscription"]["state"] == "trial" and card["subscription"]["plan"]["code"] == "pro"
    assert card["counts"] == {
        "accounts": 2,
        "posts": 1,
        "campaigns": 1,
        "active_campaigns": 1,
        "publications": 5,
        "ai_requests": 0,
    }
    assert any(e["action"] == "admin.user.note" for e in card["audit"])
    assert "password_hash" not in card


# ---- block ----


async def test_block_ends_everything_and_unblock_lets_back_in(world):
    w = world
    r = await send(w, "POST", f"/users/{w.anna.id}/block", {"reason": "  spam complaints "})
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["blocked_reason"]) == ("blocked", "spam complaints")
    await w.db.refresh(w.camp)
    await w.db.refresh(w.group)
    await w.db.refresh(w.queued)
    assert w.camp.status == CampaignStatus.PAUSED and w.group.status == InteractionGroupStatus.PAUSED
    assert (w.queued.status, w.queued.error_code) == (PublicationStatus.SKIPPED, "CAMPAIGN_PAUSED")
    token = await w.db.scalar(select(RefreshToken).where(RefreshToken.user_id == w.anna.id))
    assert token.revoked_at is not None
    with pytest.raises(AuthError) as err:
        await authenticate(w.db, "anna@x.io", PASSWORD)
    assert err.value.code == "USER_BLOCKED"
    assert (await w.c.get("/api/v1/me", headers=auth(w.anna))).status_code == 403
    entry = await last_audit(w.db, "admin.user.block")
    assert (entry.actor_user_id, entry.target_id) == (w.admin.id, w.anna.id)
    assert entry.data["reason"] == "spam complaints" and entry.data["campaigns_paused"] == 1

    r = await send(w, "POST", f"/users/{w.anna.id}/unblock")
    assert r.json()["status"] == "active" and r.json()["blocked_reason"] is None
    assert (await w.c.get("/api/v1/me", headers=auth(w.anna))).status_code == 200
    await w.db.refresh(w.camp)
    assert w.camp.status == CampaignStatus.PAUSED  # the user starts it again when ready


async def test_a_reason_is_required(world):
    w = world
    for body in ({}, {"reason": ""}):
        assert (await send(w, "POST", f"/users/{w.anna.id}/block", body)).status_code == 422


# ---- who can touch whom ----


async def test_admins_manage_users_but_not_each_other_or_themselves(world):
    w = world
    other = await make(w.db, "admin2@x.io", UserRole.ADMIN)
    await w.db.commit()
    for target in (w.owner, other):
        r = await send(w, "POST", f"/users/{target.id}/block", {"reason": "x"})
        assert (r.status_code, r.json()["code"]) == (403, "CANNOT_MANAGE_ADMIN")
    r = await send(w, "POST", f"/users/{w.admin.id}/block", {"reason": "x"})
    assert (r.status_code, r.json()["code"]) == (403, "CANNOT_CHANGE_SELF")
    r = await send(w, "POST", f"/users/{other.id}/block", {"reason": "x"}, who=w.owner)  # an owner may
    assert r.status_code == 200
    r = await send(w, "POST", f"/users/{w.owner.id}/block", {"reason": "x"}, who=w.owner)
    assert r.json()["code"] == "CANNOT_CHANGE_SELF"


# ---- restrictions ----


async def test_own_limits_replace_the_plans_and_can_be_unlimited(world):
    w = world
    body = {"limit_overrides": {"accounts": 10, "active_campaigns": None}, "restrictions": []}
    r = await send(w, "PUT", f"/users/{w.anna.id}/restrictions", body)
    assert r.status_code == 200, r.text
    card = r.json()
    assert card["limit_overrides"] == {"accounts": 10, "active_campaigns": None} and card["restricted"] is True
    limits = {x["kind"]: x["limit"] for x in card["subscription"]["limits"]}
    assert (
        limits["accounts"] == 10 and limits["active_campaigns"] is None and limits["ai_generations"] == 1000
    )  # the rest: plan
    ent = await get_entitlement(w.db, w.anna.id)
    assert ent.limit(LimitKind.ACCOUNTS) == 10 and ent.limit(LimitKind.ACTIVE_CAMPAIGNS) is None

    r = await send(
        w, "PUT", f"/users/{w.anna.id}/restrictions", {"limit_overrides": {"accounts": 2}}
    )  # replaces the whole set
    card = r.json()
    assert card["limit_overrides"] == {"accounts": 2}
    get_settings().billing_enforce = True
    try:
        with pytest.raises(PlanLimitError) as err:  # anna already has 2 accounts
            await check_limit(w.db, w.anna.id, LimitKind.ACCOUNTS)
        assert err.value.params["limit"] == 2
    finally:
        get_settings().billing_enforce = False

    r = await send(w, "PUT", f"/users/{w.anna.id}/restrictions", {})
    assert r.json()["limit_overrides"] == {} and r.json()["restricted"] is False


async def test_forbidden_features_answer_403_even_without_billing(world, monkeypatch):
    w = world
    r = await send(
        w, "PUT", f"/users/{w.anna.id}/restrictions", {"restrictions": ["ai", "new_campaigns", "new_accounts", "ai"]}
    )
    assert r.json()["restrictions"] == ["ai", "new_accounts", "new_campaigns"]
    for kind in (LimitKind.AI_GENERATIONS, LimitKind.ACCOUNTS, LimitKind.ACTIVE_CAMPAIGNS):
        with pytest.raises(FeatureRestricted) as err:
            await check_limit(w.db, w.anna.id, kind)
        assert err.value.code == "FEATURE_RESTRICTED" and err.value.kind == "forbidden"
    await check_limit(w.db, w.anna.id, LimitKind.PUBLICATIONS_PER_DAY)  # not a feature
    await check_limit(w.db, w.bob.id, LimitKind.AI_GENERATIONS)  # someone else is not affected

    api = await w.c.post("/api/v1/campaigns", json={"name": "New"}, headers=auth(w.anna))
    assert (api.status_code, api.json()["code"]) == (403, "FEATURE_RESTRICTED")
    assert api.json()["params"] == {"feature": "new_campaigns"}
    ai = await w.c.post("/api/v1/ai/generate", json={"task": "Coffee"}, headers=auth(w.anna))
    assert (ai.status_code, ai.json()["code"]) == (403, "FEATURE_RESTRICTED")
    assert (await w.c.get("/api/v1/campaigns", headers=auth(w.anna))).status_code == 200  # viewing is fine
    entry = await last_audit(w.db, "admin.user.restrict")
    assert (
        entry.data["new"]["restrictions"] == ["ai", "new_accounts", "new_campaigns"]
        and entry.data["old"]["restrictions"] is None
    )


async def test_unknown_limits_and_features_are_rejected(world):
    w = world
    for body in ({"limit_overrides": {"cheese": 1}}, {"restrictions": ["fly"]}, {"limit_overrides": {"accounts": -1}}):
        r = await send(w, "PUT", f"/users/{w.anna.id}/restrictions", body)
        assert r.status_code == 422, body


# ---- subscription, campaigns, role, password, sessions ----


async def test_grant_a_plan_and_stop_campaigns(world):
    w = world
    r = await send(w, "POST", f"/users/{w.anna.id}/subscription", {"plan_code": "business", "days": 90})
    assert r.status_code == 200, r.text
    sub = r.json()["subscription"]
    assert (sub["plan"]["code"], sub["state"]) == ("business", "active")
    assert 89 < (datetime.fromisoformat(sub["active_until"]) - NOW).days + 1 <= 91
    entry = await last_audit(w.db, "admin.user.grant")
    assert entry.data["plan"] == "business" and entry.data["days"] == 90
    r = await send(w, "POST", f"/users/{w.anna.id}/subscription", {"plan_code": "gold", "days": 5})
    assert (r.status_code, r.json()["code"]) == (422, "PLAN_NOT_FOUND")
    assert (
        await send(w, "POST", f"/users/{w.anna.id}/subscription", {"plan_code": "pro", "days": 0})
    ).status_code == 422

    r = await send(w, "POST", f"/users/{w.anna.id}/stop-campaigns")
    assert r.json() == {"stopped": 1}
    await w.db.refresh(w.camp)
    assert w.camp.status == CampaignStatus.FINISHED
    assert (await send(w, "POST", f"/users/{w.anna.id}/stop-campaigns")).json() == {"stopped": 0}


async def test_only_an_owner_changes_roles(world):
    w = world
    r = await send(w, "PUT", f"/users/{w.anna.id}/role", {"role": "admin"})
    assert (r.status_code, r.json()["code"]) == (403, "FORBIDDEN")  # the route itself is for owners
    r = await send(w, "PUT", f"/users/{w.anna.id}/role", {"role": "admin"}, who=w.owner)
    assert r.status_code == 200 and r.json()["role"] == "admin"
    assert (await get(w, "/users", who=w.anna)).status_code == 200  # she is an admin now
    entry = await last_audit(w.db, "admin.user.role")
    assert (entry.data["old"], entry.data["new"]) == ("user", "admin")
    r = await send(w, "PUT", f"/users/{w.owner.id}/role", {"role": "user"}, who=w.owner)
    assert r.json()["code"] == "CANNOT_CHANGE_SELF"
    assert (await send(w, "PUT", f"/users/{w.bob.id}/role", {"role": "king"}, who=w.owner)).status_code == 422


async def test_reset_password_and_end_sessions(world):
    w = world
    r = await send(w, "POST", f"/users/{w.anna.id}/reset-password")
    assert r.status_code == 200
    password = r.json()["temporary_password"]
    assert len(password) >= 12 and password != PASSWORD
    assert (await authenticate(w.db, "anna@x.io", password)).id == w.anna.id
    with pytest.raises(AuthError):
        await authenticate(w.db, "anna@x.io", PASSWORD)
    token = await w.db.scalar(select(RefreshToken).where(RefreshToken.user_id == w.anna.id))
    assert token.revoked_at is not None
    entry = await last_audit(w.db, "admin.user.reset_password")
    assert password not in str(entry.data) and entry.target_id == w.anna.id  # the log never holds the password

    w.db.add(RefreshToken(user_id=w.bob.id, token_hash="t2", family_id="g", expires_at=NOW + timedelta(days=5)))
    await w.db.commit()
    assert (await send(w, "POST", f"/users/{w.bob.id}/logout")).status_code == 204
    token = await w.db.scalar(select(RefreshToken).where(RefreshToken.user_id == w.bob.id))
    assert token.revoked_at is not None
    assert (await send(w, "POST", f"/users/{w.owner.id}/reset-password")).json()["code"] == "CANNOT_MANAGE_ADMIN"


async def test_every_action_leaves_an_audit_entry_with_the_admins_ip(world):
    w = world
    await send(w, "PUT", f"/users/{w.bob.id}/note", {"note": "vip"})
    await send(w, "POST", f"/users/{w.bob.id}/logout")
    entries = list(await w.db.scalars(select(AuditLog).where(AuditLog.action.like("admin.user.%"))))
    assert {e.action for e in entries} == {"admin.user.note", "admin.user.logout"}
    assert all(e.actor_user_id == w.admin.id and e.target_id == w.bob.id and e.ip for e in entries)
    assert "vip" not in str([e.data for e in entries])  # the note's text is not copied into the log
