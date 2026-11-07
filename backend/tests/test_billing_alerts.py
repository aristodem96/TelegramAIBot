from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core import crypto
from app.core.config import get_settings
from app.models import AiUsage, Campaign, Problem, Subscription, TgAccount, User
from app.models.enums import CampaignStatus, ProblemSeverity, ProblemType
from app.services.analytics.problems import reconcile
from app.services.billing.alerts import detect_billing
from app.services.billing.plans import ensure_default_plans, get_plan

NOW = datetime(2026, 3, 10, 12, tzinfo=UTC)
T = ProblemType


@pytest.fixture(autouse=True)
def enforce(monkeypatch):
    monkeypatch.setattr(get_settings(), "billing_enforce", True)


async def user_on(db, plan: str, until: timedelta, *, trial=False, email="a@x.io") -> User:
    user = User(email=email)
    db.add(user)
    await db.flush()
    await ensure_default_plans(db)
    p = await get_plan(db, plan)
    db.add(Subscription(user_id=user.id, plan_id=p.id, started_at=NOW, active_until=NOW + until, is_trial=trial))
    await db.flush()
    return user


def kinds(findings, user):
    return sorted((f.type.value, f.variant) for f in findings if f.user_id == user.id)


async def test_subscription_states_make_the_right_problem(db):
    fine = await user_on(db, "pro", timedelta(days=20), email="fine@x.io")
    soon = await user_on(db, "pro", timedelta(days=2, hours=3), email="soon@x.io")
    trial = await user_on(db, "start", timedelta(hours=10), trial=True, email="trial@x.io")
    grace = await user_on(db, "pro", -timedelta(days=1), email="grace@x.io")
    ended = await user_on(db, "pro", -timedelta(days=5), email="ended@x.io")
    found = await detect_billing(db, NOW)
    assert kinds(found, fine) == []
    assert kinds(found, soon) == [("subscription_expiring", "")]
    assert kinds(found, trial) == [("subscription_expiring", "")]
    assert kinds(found, grace) == [("subscription_expiring", "")]
    assert kinds(found, ended) == [("subscription_expired", "")]
    by_user = {f.user_id: f.details for f in found}
    assert (
        by_user[soon.id]["days"] == 3 and by_user[soon.id]["state"] == "active" and by_user[soon.id]["trial"] is False
    )
    assert by_user[trial.id]["days"] == 1 and by_user[trial.id]["trial"] is True
    assert by_user[grace.id]["state"] == "grace" and by_user[grace.id]["days"] == 0


async def test_reminder_window_follows_the_setting(db, monkeypatch):
    user = await user_on(db, "pro", timedelta(days=5))
    assert await detect_billing(db, NOW) == []
    monkeypatch.setattr(get_settings(), "billing_reminder_days", 7)
    assert kinds(await detect_billing(db, NOW), user) == [("subscription_expiring", "")]


async def test_plan_limits_stock_versus_consumed(db):
    user = await user_on(db, "start", timedelta(days=20))  # 3 accounts, 3 campaigns, 100 AI requests
    for i in range(3):  # exactly at the limit
        db.add(TgAccount(user_id=user.id, tg_user_id=i + 1, session_enc=crypto.encrypt("S")))
        db.add(Campaign(user_id=user.id, name=f"c{i}", status=CampaignStatus.ACTIVE))
    db.add_all(
        [AiUsage(user_id=user.id, kind="generate", model="m", created_at=NOW - timedelta(days=1)) for _ in range(100)]
    )
    await db.flush()
    found = await detect_billing(db, NOW)
    # full stock (3 of 3) is fine; a used-up AI quota blocks work and is reported
    assert kinds(found, user) == [("plan_limit", "ai_generations")]
    assert found[0].details == {"kind": "ai_generations", "limit": 100, "used": 100, "plan": "start"}
    db.add(TgAccount(user_id=user.id, tg_user_id=99, session_enc=crypto.encrypt("S")))  # now over the limit
    await db.flush()
    assert kinds(await detect_billing(db, NOW), user) == [("plan_limit", "accounts"), ("plan_limit", "ai_generations")]


async def test_unlimited_plan_and_expired_users_have_no_limit_problems(db):
    biz = await user_on(db, "business", timedelta(days=20), email="biz@x.io")
    ended = await user_on(db, "start", -timedelta(days=9), email="old@x.io")
    for user in (biz, ended):
        for i in range(5):
            db.add(Campaign(user_id=user.id, name=f"c{i}", status=CampaignStatus.ACTIVE))
    await db.flush()
    found = await detect_billing(db, NOW)
    assert kinds(found, biz) == []  # Business: no campaign limit
    assert kinds(found, ended) == [("subscription_expired", "")]  # not "limit" too: nothing runs anyway


async def test_nothing_without_enforcement(db, monkeypatch):
    await user_on(db, "pro", -timedelta(days=9))
    monkeypatch.setattr(get_settings(), "billing_enforce", False)
    assert await detect_billing(db, NOW) == []


async def test_reconcile_opens_keeps_and_closes_billing_problems(db):
    user = await user_on(db, "start", timedelta(days=1))
    db.add_all([AiUsage(user_id=user.id, kind="edit", model="m", created_at=NOW) for _ in range(100)])
    await db.flush()
    opened, resolved = await reconcile(db, NOW)
    assert (opened, resolved) == (2, 0)
    rows = {p.type: p for p in await db.scalars(select(Problem).where(Problem.resolved_at.is_(None)))}
    assert rows[T.SUBSCRIPTION_EXPIRING].severity == ProblemSeverity.WARNING
    assert rows[T.PLAN_LIMIT].details["kind"] == "ai_generations"
    assert rows[T.PLAN_LIMIT].key.endswith(":ai_generations")
    assert await reconcile(db, NOW + timedelta(minutes=5)) == (0, 0)  # the same problems stay open, no duplicates

    sub = await db.scalar(select(Subscription))
    sub.active_until = NOW + timedelta(days=30)  # the user paid
    plan = await get_plan(db, "pro")
    sub.plan_id = plan.id
    await db.flush()
    assert await reconcile(db, NOW + timedelta(minutes=10)) == (0, 2)
    assert list(await db.scalars(select(Problem).where(Problem.resolved_at.is_(None)))) == []

    sub.active_until = NOW - timedelta(days=10)  # and later it ended
    await db.flush()
    opened, _ = await reconcile(db, NOW + timedelta(minutes=15))
    assert opened == 1
    problem = await db.scalar(select(Problem).where(Problem.resolved_at.is_(None)))
    assert (problem.type, problem.severity) == (T.SUBSCRIPTION_EXPIRED, ProblemSeverity.CRITICAL)
