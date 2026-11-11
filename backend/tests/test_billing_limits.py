import itertools
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select

from app.api.deps import get_throttle
from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import (
    AiUsage,
    Campaign,
    CampaignDue,
    InteractionGroup,
    Plan,
    Publication,
    Subscription,
    TgAccount,
    User,
)
from app.models.enums import (
    CampaignStatus,
    InteractionGroupStatus,
    InteractionIntensity,
    LimitKind,
    PublicationStatus,
    TargetMode,
)
from app.services.auth import Throttle
from app.services.billing.expiry import pause_expired
from app.services.billing.limits import (
    PlanLimitError,
    SubscriptionExpired,
    check_limit,
    require_running,
    send_budget,
    send_gate,
)
from app.services.billing.subscription import grant_plan, grant_trial
from app.services.posting import ai_campaign
from app.services.posting.campaigns import create_campaign, start_campaign
from app.services.posting.planner import plan_campaign
from app.services.telegram.publisher import Publisher

from tests.test_auth import FakeCounter  # isort: skip
from tests.test_planner import run, seed  # isort: skip

NOW = datetime.now(UTC)  # the billing code reads the clock itself where `now` is not passed


@pytest.fixture(autouse=True)
def enforce(monkeypatch):
    monkeypatch.setattr(get_settings(), "billing_enforce", True)


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


async def user_with(db, plan: str | None, *, days: float = 30, email="a@x.io") -> User:
    """A user whose subscription ends in `days` (negative: already ended); `None` = no subscription at all."""
    user = User(email=email)
    db.add(user)
    await db.flush()
    if plan is not None:
        await grant_trial(db, user.id)
        sub = await grant_plan(db, user.id, plan, 30)
        sub.active_until = NOW + timedelta(days=days)
    return user


_tg_ids = itertools.count(1000)


def add_accounts(db, user, n):
    db.add_all([TgAccount(user_id=user.id, tg_user_id=next(_tg_ids), session_enc="x") for _ in range(n)])


# ---- the checks ----


async def test_limit_refuses_only_what_would_pass_it(db):
    user = await user_with(db, "start")  # 3 accounts
    add_accounts(db, user, 2)
    await db.flush()
    await check_limit(db, user.id, LimitKind.ACCOUNTS)  # the third fits
    add_accounts(db, user, 1)
    await db.flush()
    with pytest.raises(PlanLimitError) as err:
        await check_limit(db, user.id, LimitKind.ACCOUNTS)
    assert err.value.code == "PLAN_LIMIT" and err.value.kind == "payment_required"
    assert err.value.params == {"kind": "accounts", "limit": 3, "used": 3, "plan": "start"}
    with pytest.raises(PlanLimitError):  # several at once: 3 + 2 > 3
        await check_limit(db, user.id, LimitKind.ACCOUNTS, add=2)


async def test_over_limit_after_a_downgrade_blocks_new_but_keeps_old(db):
    user = await user_with(db, "start")
    add_accounts(db, user, 5)  # more than Start allows: nothing is removed
    await db.flush()
    with pytest.raises(PlanLimitError):
        await check_limit(db, user.id, LimitKind.ACCOUNTS)
    assert len(list(await db.scalars(select(TgAccount)))) == 5


async def test_unlimited_and_higher_plans(db):
    user = await user_with(db, "business")
    for i in range(5):
        db.add(Campaign(user_id=user.id, name=f"c{i}", status=CampaignStatus.ACTIVE))
    await db.flush()
    await check_limit(db, user.id, LimitKind.ACTIVE_CAMPAIGNS)  # Business: no campaign limit


async def test_subscription_states_decide_who_may_start(db):
    running = await user_with(db, "start", days=5, email="r@x.io")
    grace = await user_with(db, "start", days=-2, email="g@x.io")
    expired = await user_with(db, "start", days=-3.5, email="e@x.io")
    nothing = await user_with(db, None, email="n@x.io")
    await db.flush()
    assert await require_running(db, running.id) is not None
    assert await require_running(db, grace.id) is not None  # grace: everything still works
    for user in (expired, nothing):
        with pytest.raises(SubscriptionExpired) as err:
            await require_running(db, user.id)
        assert err.value.code == "SUBSCRIPTION_EXPIRED"
        with pytest.raises(SubscriptionExpired):  # any limit check says the same
            await check_limit(db, user.id, LimitKind.AI_GENERATIONS)


async def test_nothing_is_checked_when_enforcement_is_off(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "billing_enforce", False)
    user = await user_with(db, None)
    await db.flush()
    assert await require_running(db, user.id) is None
    await check_limit(db, user.id, LimitKind.ACCOUNTS)
    assert (await send_budget(db, user.id)).room is None and await send_gate(db, user.id) is None


async def test_campaigns_are_created_and_started_within_the_plan(db):
    expired = await user_with(db, "start", days=-5, email="e@x.io")
    with pytest.raises(SubscriptionExpired):
        await create_campaign(db, expired.id, "New")
    user = await user_with(db, "start", email="u@x.io")
    for i in range(3):  # Start: 3 active campaigns
        db.add(Campaign(user_id=user.id, name=f"c{i}", status=CampaignStatus.ACTIVE))
    draft = await create_campaign(db, user.id, "Fourth")  # a draft does not count
    with pytest.raises(PlanLimitError) as err:
        await start_campaign(db, draft)
    assert err.value.params["limit"] == 3 and draft.status == CampaignStatus.DRAFT


# ---- sending ----


async def test_send_budget_counts_sent_and_queued(db):
    camp, (a1, _), (g, _), (p1, _) = await seed(db)
    user_id = camp.user_id
    sub = await grant_trial(db, user_id)
    plan = await db.get(Plan, sub.plan_id)
    plan.max_publications_per_day = 4

    def pub(status, sent=None):
        return Publication(user_id=user_id, account_id=a1.id, chat_id=g.id, post_id=p1.id, status=status,
                           scheduled_at=sent or NOW, sent_at=sent)  # fmt: skip

    db.add_all(
        [
            pub(PublicationStatus.SENT, NOW - timedelta(hours=2)),
            pub(PublicationStatus.SENT, NOW - timedelta(hours=30)),  # outside the window
            pub(PublicationStatus.PENDING),
            pub(PublicationStatus.RETRY),
            pub(PublicationStatus.FAILED),
        ]
    )
    await db.flush()
    budget = await send_budget(db, user_id, NOW)
    assert (budget.room, budget.blocked) == (1, None)  # 4 - 1 sent - 2 queued
    db.add(pub(PublicationStatus.PENDING))
    await db.flush()
    budget = await send_budget(db, user_id, NOW)
    assert (budget.room, budget.blocked) == (0, "PLAN_LIMIT")


async def test_planner_stops_at_the_daily_limit(db):
    camp, (a1, a2), (g, ch), _ = await seed(db, target_mode=TargetMode.MIXED)
    sub = await grant_trial(db, camp.user_id)
    plan = await db.get(Plan, sub.plan_id)
    plan.max_publications_per_day = 1  # two targets (group + channel), room for one
    await db.commit()
    result = await run(db, camp, NOW)
    assert result.created == 2 and result.skipped == []  # both chats are due
    pubs = list(await db.scalars(select(Publication)))
    assert len(pubs) == 1  # the plan has room for one send: the other chat waits (it is not dropped)
    assert await db.scalar(select(func.count()).select_from(CampaignDue)) == 1


async def test_planner_plans_nothing_for_an_ended_subscription(db):
    camp, *_ = await seed(db)
    await grant_trial(db, camp.user_id)
    (await db.scalar(select(Subscription))).active_until = NOW - timedelta(days=10)
    await db.commit()
    result = await plan_campaign(db, camp, NOW)
    assert result.created == 0 and {c for _, c in result.skipped} == {"SUBSCRIPTION_EXPIRED"}


async def test_send_gate_waits_for_the_oldest_send_to_age_out(db):
    camp, (a1, _), (g, _), (p1, _) = await seed(db)
    sub = await grant_trial(db, camp.user_id)
    (await db.get(Plan, sub.plan_id)).max_publications_per_day = 2
    for hours in (1, 5, 30):
        db.add(
            Publication(
                user_id=camp.user_id, account_id=a1.id, chat_id=g.id, post_id=p1.id, status=PublicationStatus.SENT,
                scheduled_at=NOW, sent_at=NOW - timedelta(hours=hours),
            )
        )  # fmt: skip
    await db.flush()
    gate = await send_gate(db, camp.user_id, NOW)
    assert gate and gate.code == "PLAN_LIMIT"
    assert gate.retry_at == NOW - timedelta(hours=5) + timedelta(
        hours=24
    )  # a slot frees when the 5 h old send ages out
    sub.active_until = NOW - timedelta(days=9)
    gate = await send_gate(db, camp.user_id, NOW)
    assert gate and (gate.code, gate.retry_at) == ("SUBSCRIPTION_EXPIRED", None)


async def test_publisher_skips_after_the_subscription_ends_and_delays_at_the_limit(db):
    camp, (a1, _), (g, _), (p1, _) = await seed(db)
    sub = await grant_trial(db, camp.user_id)
    plan = await db.get(Plan, sub.plan_id)
    plan.max_publications_per_day = 1
    db.add(Publication(user_id=camp.user_id, account_id=a1.id, chat_id=g.id, post_id=p1.id,
                       status=PublicationStatus.SENT, scheduled_at=NOW, sent_at=NOW - timedelta(hours=1)))  # fmt: skip
    waiting = Publication(user_id=camp.user_id, account_id=a1.id, chat_id=g.id, post_id=p1.id, campaign_id=camp.id,
                          status=PublicationStatus.PENDING, scheduled_at=NOW)  # fmt: skip
    db.add(waiting)
    await db.commit()

    outcome = await Publisher(db).publish(waiting.id)  # never reaches Telegram: the gate answers first
    assert (outcome.status, outcome.code) == (PublicationStatus.RETRY, "PLAN_LIMIT")
    assert abs(outcome.retry_at - (NOW + timedelta(hours=23))) < timedelta(seconds=5)

    sub.active_until = NOW - timedelta(days=9)
    await db.commit()
    outcome = await Publisher(db).publish(waiting.id)
    assert (outcome.status, outcome.code) == (PublicationStatus.SKIPPED, "SUBSCRIPTION_EXPIRED")


async def test_ai_campaign_filling_stops_at_the_quota(db):
    camp, *_ = await seed(db)
    sub = await grant_trial(db, camp.user_id)
    (await db.get(Plan, sub.plan_id)).max_ai_generations = 1
    db.add(AiUsage(user_id=camp.user_id, kind="generate", model="m"))
    await db.commit()
    assert await ai_campaign.fill_campaign(db, camp.id) == "noop"  # not an AI campaign
    camp.ai_mode = "auto"
    await db.commit()
    assert await ai_campaign.fill_campaign(db, camp.id) == "blocked PLAN_LIMIT"


# ---- pausing after the grace period ----


async def test_expiry_pauses_campaigns_and_groups_only_of_ended_subscriptions(db):
    seeded, (acc, _), (chat, _), (post, _) = await seed(db)  # real rows for the sends of the ended user
    ended = await db.get(User, seeded.user_id)
    await grant_trial(db, ended.id)
    (await db.scalar(select(Subscription).where(Subscription.user_id == ended.id))).active_until = NOW - timedelta(
        days=4
    )
    seeded.status = CampaignStatus.PAUSED  # the seed's own campaign stays out of the count
    grace = await user_with(db, "start", days=-1, email="g@x.io")
    paid = await user_with(db, "pro", email="p@x.io")
    await db.flush()
    camps = {}
    for name, user in (("ended", ended), ("grace", grace), ("paid", paid)):
        camps[name] = Campaign(user_id=user.id, name=name, status=CampaignStatus.ACTIVE)
        db.add(camps[name])
        db.add(InteractionGroup(user_id=user.id, name=name, status=InteractionGroupStatus.ACTIVE,
                                intensity=InteractionIntensity.MEDIUM, active_from_hour=9, active_to_hour=23,
                                timezone="UTC"))  # fmt: skip
    await db.flush()
    queued = Publication(user_id=ended.id, account_id=acc.id, chat_id=chat.id, post_id=post.id,
                         campaign_id=camps["ended"].id, status=PublicationStatus.PENDING, scheduled_at=NOW)  # fmt: skip
    db.add(queued)
    await db.commit()
    assert await pause_expired(db, NOW) == (1, 1)
    await db.commit()
    for camp in camps.values():
        await db.refresh(camp)
    assert {k: c.status for k, c in camps.items()} == {
        "ended": CampaignStatus.PAUSED,
        "grace": CampaignStatus.ACTIVE,
        "paid": CampaignStatus.ACTIVE,
    }
    groups = {g.name: g.status for g in await db.scalars(select(InteractionGroup))}
    assert groups == {
        "ended": InteractionGroupStatus.PAUSED,
        "grace": InteractionGroupStatus.ACTIVE,
        "paid": InteractionGroupStatus.ACTIVE,
    }
    await db.refresh(queued)
    assert (queued.status, queued.error_code) == (PublicationStatus.SKIPPED, "CAMPAIGN_PAUSED")
    assert await pause_expired(db, NOW) == (0, 0)  # nothing left to do


# ---- the API ----


@pytest.fixture
async def api(db):
    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_throttle] = lambda: Throttle(FakeCounter())
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield client


async def test_ai_request_is_refused_with_402_over_the_quota(api, db):
    user = await user_with(db, "start")
    db.add_all([AiUsage(user_id=user.id, kind="generate", model="m") for _ in range(100)])
    await db.commit()
    r = await api.post("/api/v1/ai/generate", json={"task": "Coffee"}, headers=auth(user))
    assert r.status_code == 402
    assert r.json()["code"] == "PLAN_LIMIT" and r.json()["params"]["kind"] == "ai_generations"


async def test_expired_user_cannot_create_a_campaign(api, db):
    user = await user_with(db, "start", days=-10)
    await db.commit()
    r = await api.post("/api/v1/campaigns", json={"name": "New"}, headers=auth(user))
    assert r.status_code == 402 and r.json()["code"] == "SUBSCRIPTION_EXPIRED"
    assert (await api.get("/api/v1/campaigns", headers=auth(user))).status_code == 200  # viewing still works


async def test_account_import_and_login_are_refused_at_the_limit(api, db):
    user = await user_with(db, "start")
    add_accounts(db, user, 3)
    await db.commit()
    files = {"files": ("a.session", b"x")}
    r = await api.post("/api/v1/accounts/imports", files=files, headers=auth(user))
    assert r.status_code == 402 and r.json()["code"] == "PLAN_LIMIT"
    r = await api.post("/api/v1/accounts/login/start", json={"phone": "+380501234567"}, headers=auth(user))
    assert r.status_code == 402 and r.json()["code"] == "PLAN_LIMIT"


async def test_interaction_group_does_not_start_after_expiry(api, db):
    user = await user_with(db, "start", days=-10)
    group = InteractionGroup(user_id=user.id, name="g", intensity=InteractionIntensity.MEDIUM, active_from_hour=9,
                             active_to_hour=23, timezone="UTC", status=InteractionGroupStatus.PAUSED)  # fmt: skip
    db.add(group)
    await db.commit()
    r = await api.post(f"/api/v1/interaction/groups/{group.id}/start", headers=auth(user))
    assert r.status_code == 402 and r.json()["code"] == "SUBSCRIPTION_EXPIRED"
