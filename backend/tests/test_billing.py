from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.core import crypto
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import (
    AccountChat,
    AiUsage,
    Campaign,
    Chat,
    JoinItem,
    JoinTask,
    Plan,
    Post,
    Publication,
    Subscription,
    TgAccount,
    User,
)
from app.models.enums import (
    AccountStatus,
    CampaignStatus,
    ChatType,
    JoinItemStatus,
    LimitKind,
    PublicationStatus,
    SubscriptionState,
)
from app.services.billing.plans import DEFAULT_PLANS, ensure_default_plans, list_plans
from app.services.billing.subscription import BillingError, get_entitlement, grant_plan, grant_trial, state_of
from app.services.billing.usage import chats_of_account, get_usage

NOW = datetime(2026, 3, 10, 12, tzinfo=UTC)
T = SubscriptionState


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


async def new_user(db, email="a@x.io") -> User:
    user = User(email=email)
    db.add(user)
    await db.flush()
    return user


def sub(until, trial=False) -> Subscription:
    return Subscription(user_id=1, plan_id=1, started_at=NOW, active_until=until, is_trial=trial)


@pytest.mark.parametrize(
    ("until", "trial", "expected"),
    [
        (NOW + timedelta(seconds=1), True, T.TRIAL),
        (NOW + timedelta(days=9), False, T.ACTIVE),
        (NOW, False, T.GRACE),  # the end moment itself already counts as ended
        (NOW - timedelta(days=2, hours=23), False, T.GRACE),
        (NOW - timedelta(days=3), False, T.EXPIRED),
        (NOW - timedelta(days=30), True, T.EXPIRED),
    ],
)
def test_state_of(until, trial, expected):
    assert state_of(sub(until, trial), NOW, grace_days=3) == expected


def test_state_without_grace():
    assert state_of(sub(NOW), NOW, grace_days=0) == T.EXPIRED


async def test_default_plans_are_inserted_once_and_never_overwritten(db):
    await ensure_default_plans(db)
    pro = (await list_plans(db))[1]
    pro.price_usdt = 45
    await ensure_default_plans(db)
    plans = await list_plans(db)
    assert [p.code for p in plans] == [s.code for s in DEFAULT_PLANS] == ["start", "pro", "business"]
    assert float(plans[1].price_usdt) == 45  # the owner's edit survives
    assert plans[2].max_active_campaigns is None  # Business: no campaign limit


async def test_inactive_plan_is_not_offered(db):
    await ensure_default_plans(db)
    (await list_plans(db))[2].is_active = False
    assert [p.code for p in await list_plans(db)] == ["start", "pro"]
    assert len(await list_plans(db, only_active=False)) == 3


async def test_trial_is_given_once(db):
    user = await new_user(db)
    first = await grant_trial(db, user.id, NOW)
    assert first and first.is_trial and first.active_until == NOW + timedelta(days=3)
    assert await grant_trial(db, user.id, NOW + timedelta(days=30)) is None  # no second trial
    ent = await get_entitlement(db, user.id, NOW + timedelta(hours=1))
    assert (ent.state, ent.plan.code, ent.is_running) == (T.TRIAL, "pro", True)  # the trial shows Pro (ADR-058)
    assert ent.limit(LimitKind.ACCOUNTS) == 15


async def test_trial_days_zero_gives_nothing(db, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "billing_trial_days", 0)
    user = await new_user(db)
    assert await grant_trial(db, user.id, NOW) is None


async def test_user_without_subscription_is_expired(db):
    user = await new_user(db)
    ent = await get_entitlement(db, user.id, NOW)
    assert (ent.state, ent.plan.code, ent.is_running) == (T.EXPIRED, "pro", False)
    assert ent.active_until is None


async def test_entitlement_follows_the_dates(db):
    user = await new_user(db)
    await grant_trial(db, user.id, NOW)
    states = []
    for hours in (0, 71, 73, 72 + 71, 72 + 73):
        states.append((await get_entitlement(db, user.id, NOW + timedelta(hours=hours))).state)
    assert states == [T.TRIAL, T.TRIAL, T.GRACE, T.GRACE, T.EXPIRED]
    ent = await get_entitlement(db, user.id, NOW)
    assert ent.grace_until == NOW + timedelta(days=6)


async def test_grant_plan_starts_extends_and_switches(db):
    user = await new_user(db)
    await grant_trial(db, user.id, NOW)
    s = await grant_plan(db, user.id, "pro", 30, NOW)  # the trial is replaced by a paid plan
    assert (s.is_trial, s.active_until) == (False, NOW + timedelta(days=30))
    s = await grant_plan(db, user.id, "pro", 30, NOW + timedelta(days=10))  # extended from the end
    assert s.active_until == NOW + timedelta(days=60)
    s = await grant_plan(db, user.id, "business", 5, NOW + timedelta(days=10))  # another plan starts now
    assert s.active_until == NOW + timedelta(days=15)
    assert (await get_entitlement(db, user.id, NOW + timedelta(days=11))).plan.code == "business"
    with pytest.raises(BillingError):
        await grant_plan(db, user.id, "gold", 30, NOW)


async def test_usage_counts(db):
    user, other = await new_user(db), await new_user(db, "b@x.io")

    def acct(owner, i, **kw):
        return TgAccount(user_id=owner.id, tg_user_id=i, session_enc=crypto.encrypt("S"), **kw)

    one, two = acct(user, 1), acct(user, 2)
    gone = acct(user, 3, status=AccountStatus.DISCONNECTED)
    foreign = acct(other, 4)
    chats = [Chat(tg_chat_id=-1000 - i, type=ChatType.SUPERGROUP, title=f"C{i}") for i in range(3)]
    post = Post(user_id=user.id, text="x")
    db.add_all([one, two, gone, foreign, post, *chats])
    await db.flush()
    db.add_all(
        [AccountChat(account_id=one.id, chat_id=c.id) for c in chats]
        + [
            AccountChat(account_id=two.id, chat_id=chats[0].id),
            AccountChat(account_id=two.id, chat_id=chats[1].id, is_member=False),
        ]
    )
    task = JoinTask(user_id=user.id, interval_seconds=120)
    db.add(task)
    await db.flush()
    db.add_all(
        [
            JoinItem(task_id=task.id, account_id=two.id, link="a", kind="public", scheduled_at=NOW),
            JoinItem(
                task_id=task.id, account_id=two.id, link="b", kind="public", scheduled_at=NOW,
                status=JoinItemStatus.JOINED,
            ),
        ]
    )  # fmt: skip
    camp = Campaign(user_id=user.id, name="On", status=CampaignStatus.ACTIVE)
    db.add_all([camp, Campaign(user_id=user.id, name="Off", status=CampaignStatus.PAUSED)])
    await db.flush()

    def pub(status, sent):
        return Publication(user_id=user.id, account_id=one.id, chat_id=chats[0].id, post_id=post.id, status=status,
                           scheduled_at=sent or NOW, sent_at=sent)  # fmt: skip

    db.add_all(
        [
            pub(PublicationStatus.SENT, NOW - timedelta(hours=1)),
            pub(PublicationStatus.SENT, NOW - timedelta(hours=23)),
            pub(PublicationStatus.SENT, NOW - timedelta(hours=25)),  # outside the day
            pub(PublicationStatus.FAILED, None),
        ]
    )
    for kind, age in [
        ("generate", 1),
        ("edit", 29),
        ("profile", 5),
        ("persona", 5),
        ("interaction", 1),
        ("generate", 31),
    ]:
        db.add(AiUsage(user_id=user.id, kind=kind, model="m", created_at=NOW - timedelta(days=age)))
    await db.flush()

    usage = await get_usage(db, user.id, NOW)
    assert usage == {
        LimitKind.ACCOUNTS: 2,  # a disconnected account is free
        LimitKind.CHATS_PER_ACCOUNT: 3,
        LimitKind.PUBLICATIONS_PER_DAY: 2,
        LimitKind.AI_GENERATIONS: 4,  # the conversation of accounts and anything older than 30 days is not counted
        LimitKind.ACTIVE_CAMPAIGNS: 1,
        LimitKind.SEARCHES_PER_DAY: 0,
        LimitKind.DIRECT_PER_DAY: 0,
    }
    assert await chats_of_account(db, one.id) == 3
    assert await chats_of_account(db, two.id) == 2  # one member chat + one queued join


@pytest.fixture
async def api(db):
    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield client


async def test_register_gives_the_trial(api, db):
    r = await api.post(
        "/api/v1/auth/register", json={"email": "new@x.io", "password": "Str0ng-pass-123", "accept_terms": True}
    )
    assert r.status_code == 201
    user = await db.scalar(select(User).where(User.email == "new@x.io"))
    s = await db.scalar(select(Subscription).where(Subscription.user_id == user.id))
    assert s and s.is_trial
    plan = await db.get(Plan, s.plan_id)
    assert plan.code == "pro"
    assert abs((s.active_until - s.started_at) - timedelta(days=3)) < timedelta(seconds=1)


async def test_plans_api(api, db):
    user = await new_user(db)
    await ensure_default_plans(db)
    await db.commit()
    r = await api.get("/api/v1/billing/plans")  # public: the landing page shows the prices
    assert r.status_code == 200
    assert (await api.get("/api/v1/billing/plans", headers=auth(user))).json() == r.json()
    assert r.status_code == 200
    plans = r.json()
    assert [p["code"] for p in plans] == ["start", "pro", "business"]
    assert plans[0]["price_usdt"] == 15.0 and plans[2]["max_active_campaigns"] is None


async def test_subscription_api_shows_usage_and_overage(api, db):
    user = await new_user(db)
    await ensure_default_plans(db)
    await grant_plan(db, user.id, "start", 30)
    accounts = [
        TgAccount(user_id=user.id, tg_user_id=i, session_enc=crypto.encrypt("S")) for i in range(1, 5)
    ]  # 4 accounts on the Start plan (limit 3): allowed to stay, flagged as over
    db.add_all(accounts)
    await db.commit()
    r = await api.get("/api/v1/billing/subscription", headers=auth(user))
    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "active" and body["plan"]["code"] == "start"
    assert body["grace_until"] > body["active_until"]
    limits = {x["kind"]: x for x in body["limits"]}
    assert set(limits) == {k.value for k in LimitKind}
    assert limits["accounts"] == {"kind": "accounts", "limit": 3, "used": 4, "over": True}
    assert limits["active_campaigns"]["over"] is False


async def test_subscription_api_without_subscription_is_expired(api, db):
    user = await new_user(db)
    await db.commit()
    body = (await api.get("/api/v1/billing/subscription", headers=auth(user))).json()
    assert body["state"] == "expired" and body["active_until"] is None
