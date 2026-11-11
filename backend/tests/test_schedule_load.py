"""One round of a campaign over all its chats: how long it takes the busiest account (shown, never refused, ADR-040),
and the planner never piling sends up however often runs come."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import AccountChat, Campaign, Chat, Post, Publication, TgAccount, User
from app.models.enums import AccountStatus, CampaignStatus, ChatType, PublicationStatus, ScheduleType
from app.services.posting import campaigns
from app.services.posting.campaigns import TargetInput
from app.services.posting.planner import plan_campaign
from app.services.posting.schedule import shortest_gap_seconds

NOW = datetime.now(UTC).replace(microsecond=0)


@pytest.fixture
async def w(db):
    """User A: accounts a1, a2; four groups both accounts are in; a post. User B: an account."""
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()
    # No hourly limit by default, so a round is sends x pause (a limit test sets one).
    a1, a2 = (TgAccount(user_id=a.id, tg_user_id=i, session_enc="x", max_messages_per_hour=0) for i in (1, 2))
    b1 = TgAccount(user_id=b.id, tg_user_id=3, session_enc="x")
    groups = [Chat(tg_chat_id=-100 - i, type=ChatType.SUPERGROUP, title=f"g{i}") for i in range(4)]
    post = Post(user_id=a.id, text="one")
    db.add_all([a1, a2, b1, post, *groups])
    await db.flush()
    db.add_all([AccountChat(account_id=acc.id, chat_id=g.id) for acc in (a1, a2) for g in groups])
    await db.commit()
    return type("W", (), dict(a=a, b=b, a1=a1, a2=a2, b1=b1, groups=groups, post=post, db=db))


async def make(db, w, *, accounts=1, chats=2, interval=30, **extra) -> Campaign:
    return await campaigns.create_campaign(
        db,
        w.a.id,
        "Load",
        post_ids=[w.post.id],
        account_ids=[w.a1.id, w.a2.id][:accounts],
        targets=[TargetInput(g.id) for g in w.groups[:chats]],
        schedule_type="interval",
        interval_seconds=interval,
        **extra,
    )


async def round_of(db, w, **kw) -> campaigns.LoadReport:
    """Any schedule is saved; the report says how long one round takes."""
    return await campaigns.evaluate_schedule_load(db, await make(db, w, **kw))


# --- one round --------------------------------------------------------------------------------------------------------


async def test_a_pause_longer_than_the_interval_is_saved_and_reported(db, w):
    r = await round_of(db, w, accounts=1, chats=1, interval=30, pause_min_seconds=40, pause_max_seconds=60)
    assert (r.required_seconds, r.gap_seconds, r.sends_per_account, r.pause_seconds, r.account_id) == (
        60, 30, 1, 60, w.a1.id)  # fmt: skip


async def test_many_chats_for_one_account_take_longer(db, w):
    r = await round_of(db, w, accounts=1, chats=4, interval=30, pause_max_seconds=10)
    assert (r.required_seconds, r.sends_per_account) == (40, 4)


async def test_more_accounts_share_the_chats(db, w):
    r = await round_of(db, w, accounts=2, chats=4, interval=30, pause_max_seconds=10)
    assert (r.required_seconds, r.sends_per_account) == (20, 2)


async def test_the_accounts_own_interval_counts(db, w):
    w.a1.send_interval_seconds = 120
    await db.commit()
    r = await round_of(db, w, accounts=1, chats=1, interval=60)
    assert r.required_seconds == 120 and r.pause_seconds == 120


async def test_idle_activity_default_pause_counts(db, w):
    r = await round_of(db, w, accounts=1, chats=1, interval=30, idle_activity=True)
    assert r.pause_seconds == 40  # the default activity pause is 30-40 s


async def test_the_hourly_and_daily_limits_lengthen_the_round(db, w):
    w.a1.max_messages_per_hour = 2
    await db.commit()
    r = await round_of(db, w, accounts=1, chats=4, interval=30, pause_max_seconds=10)
    assert (r.required_seconds, r.pause_seconds) == (4 * 1800, 1800)  # 2 an hour: one send per 30 min, evenly
    w.a1.max_messages_per_hour, w.a1.max_messages_per_day = 0, 3
    await db.commit()
    r = await round_of(db, w, accounts=1, chats=4, interval=30, pause_max_seconds=10)
    assert r.required_seconds == 86400 + 10  # the 4th send waits a day after the 1st


async def test_a_continuous_round_counts_every_account_in_every_chat(db, w):
    c = await campaigns.create_campaign(
        db, w.a.id, "Loop", post_ids=[w.post.id], account_ids=[w.a1.id, w.a2.id],
        targets=[TargetInput(g.id) for g in w.groups], schedule_type="continuous", interval_seconds=3600,
        sender_mode="all",
        pause_min_seconds=45, pause_max_seconds=45,
    )  # fmt: skip
    r = await campaigns.evaluate_schedule_load(db, c)
    assert (r.sends_per_account, r.required_seconds, r.gap_seconds) == (4, 180, 3600)


async def test_fixed_senders_are_counted_exactly(db, w):
    targets = [TargetInput(g.id, account_id=w.a1.id) for g in w.groups[:3]]
    c = await campaigns.create_campaign(
        db, w.a.id, "Fixed", account_ids=[w.a1.id, w.a2.id], targets=targets, sender_mode="fixed",
        schedule_type="interval", interval_seconds=30, pause_max_seconds=15,
    )  # fmt: skip
    r = await campaigns.evaluate_schedule_load(db, c)
    assert (r.sends_per_account, r.required_seconds) == (3, 45)


async def test_a_dead_account_does_not_count_but_a_paused_one_does(db, w):
    w.a2.status = AccountStatus.DEAD
    await db.commit()
    assert (await round_of(db, w, accounts=2, chats=4, pause_max_seconds=10)).required_seconds == 40  # a1 alone
    w.a2.status = AccountStatus.PAUSED  # a pause passes: both accounts share the chats
    await db.commit()
    assert (await round_of(db, w, accounts=2, chats=4, pause_max_seconds=10)).required_seconds == 20


def test_round_seconds_with_limits() -> None:
    from app.services.posting.limits import Limits, round_seconds

    assert round_seconds(0, 40, Limits(30, 200)) == 0
    assert round_seconds(10, 40, Limits(30, 200)) == 400  # within the hour: only the pause
    assert round_seconds(31, 40, Limits(30, 200)) == 3600 + 40  # the 31st waits for the 1st to leave the hour
    assert round_seconds(300, 40, Limits(30, 200)) > 86400  # 200 a day: the rest goes on the next day
    assert round_seconds(5, 10, Limits(0, 0)) == 50  # 0 = no limit


def test_shortest_gap_of_a_schedule() -> None:
    kw = dict(timezone="UTC", now=datetime(2026, 11, 2, 12, 0, tzinfo=UTC))  # a Monday
    assert shortest_gap_seconds(ScheduleType.INTERVAL, interval_seconds=45) == 45
    assert shortest_gap_seconds(ScheduleType.CRON, cron="* * * * *", **kw) == 60
    assert shortest_gap_seconds(ScheduleType.CRON, cron="0 9,18 * * 1-5", **kw) == 9 * 3600
    assert shortest_gap_seconds(ScheduleType.CRON, cron="0 9 * * 1", **kw) == 7 * 86400
    assert shortest_gap_seconds(ScheduleType.ONCE) is None


# --- nothing is refused any more --------------------------------------------------------------------------------------


async def test_dense_schedules_save_and_start(db, w):
    c = await make(db, w, accounts=1, chats=4, interval=30, pause_max_seconds=60)  # a round of 4 min, runs every 30 s
    await db.commit()
    await campaigns.update_campaign(db, c, pause_max_seconds=120)
    await campaigns.start_campaign(db, c, NOW)
    assert c.status == CampaignStatus.ACTIVE
    await campaigns.create_campaign(
        db, w.a.id, "Cron", account_ids=[w.a1.id], targets=[TargetInput(w.groups[0].id)],
        schedule_type="cron", cron="* * * * *", pause_max_seconds=90,
    )  # fmt: skip


# --- a run never adds a chat still waiting from an earlier one -------------------------------------------------------


async def test_runs_skip_chats_still_waiting_so_no_queue_piles_up(db, w):
    from app.services.posting.dispatch import dispatch

    c = await make(db, w, accounts=1, chats=4, interval=30, pause_max_seconds=60)
    await campaigns.start_campaign(db, c, NOW)
    await db.commit()
    first = await plan_campaign(db, c, NOW)
    await dispatch(db, NOW)
    await db.commit()
    assert first.created == 4
    second = await plan_campaign(db, c, NOW + timedelta(seconds=30))
    assert (second.created, second.waiting, second.skipped) == (0, 4, [])
    sent = (await db.scalars(select(Publication))).one()
    sent.status, sent.sent_at = PublicationStatus.SENT, NOW + timedelta(seconds=5)  # the first chat got its post
    await db.commit()
    third = await plan_campaign(db, c, NOW + timedelta(seconds=60))
    assert (third.created, third.waiting) == (1, 3)


async def test_a_retry_waits_too(db, w):
    c = await make(db, w, accounts=1, chats=1, interval=300)
    await db.commit()
    db.add(
        Publication(user_id=w.a.id, campaign_id=c.id, account_id=w.a1.id, chat_id=w.groups[0].id, post_id=w.post.id,
                    status=PublicationStatus.RETRY, scheduled_at=NOW + timedelta(minutes=20))
    )  # fmt: skip
    await db.commit()
    result = await plan_campaign(db, c, NOW)
    assert (result.created, result.waiting, result.skipped) == (0, 1, [])


# --- the check the form uses ------------------------------------------------------------------------------------------


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def client(db):
    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


def draft(w, **over) -> dict:
    body = {
        "account_ids": [w.a1.id],
        "targets": [{"chat_id": g.id} for g in w.groups[:4]],
        "schedule_type": "interval",
        "interval_seconds": 30,
        "pause_max_seconds": 10,
    }
    return {**body, **over}


async def test_schedule_check_endpoint_answers_without_saving(db, w, client):
    r = await client.post("/api/v1/campaigns/schedule-check", json=draft(w), headers=auth(w.a))
    assert r.status_code == 200, r.text
    assert r.json() == {
        "repeating": True, "required_seconds": 40, "current_seconds": 30, "sends_per_account": 4,
        "pause_seconds": 10, "wanted_seconds": 10, "limit_per_hour": 0, "limit_per_day": 200,
        "account_id": w.a1.id, "account_name": f"#{w.a1.id}",
    }  # fmt: skip
    assert (await db.scalar(select(Campaign.id))) is None  # nothing was saved


async def test_schedule_check_of_a_one_time_campaign_and_of_foreign_accounts(db, w, client):
    once = (
        await client.post("/api/v1/campaigns/schedule-check", json=draft(w, schedule_type="once"), headers=auth(w.a))
    ).json()
    assert once["repeating"] is False
    foreign = draft(w, account_ids=[w.b1.id])  # another user's account is ignored: no senders, nothing to count
    r = (await client.post("/api/v1/campaigns/schedule-check", json=foreign, headers=auth(w.a))).json()
    assert r["sends_per_account"] == 0 and r["account_name"] is None
    assert (await client.post("/api/v1/campaigns/schedule-check", json=draft(w))).status_code == 401


async def test_the_api_saves_a_dense_schedule(db, w, client):
    body = {"name": "Dense", **draft(w), "post_ids": [w.post.id]}
    r = await client.post("/api/v1/campaigns", json=body, headers=auth(w.a))
    assert r.status_code == 201, r.text


async def test_the_owner_default_sending_limits_slow_accounts_without_their_own(db, w):
    """Owner's admin values for sending (ADR-040) are the defaults; the report says the hourly limit slows it down."""
    from app.services.settings import ACCOUNT_LIMITS, set_setting

    w.a1.max_messages_per_hour = None  # no own limit: the default applies
    await set_setting(db, ACCOUNT_LIMITS, {"tg_max_messages_per_hour": 20, "tg_max_messages_per_day": 3}, None)
    await db.commit()
    r = await round_of(db, w, accounts=1, chats=4, interval=60, pause_min_seconds=45, pause_max_seconds=45)
    assert (r.pause_seconds, r.wanted_seconds, r.limit_per_hour, r.limit_per_day) == (180, 45, 20, 3)
    assert r.required_seconds > 86400  # 4 sends, 3 a day
    w.a1.max_messages_per_hour = 0  # the account's own value wins over the owner's default
    await db.commit()
    r = await round_of(db, w, accounts=1, chats=1, interval=60, pause_min_seconds=45, pause_max_seconds=45)
    assert (r.pause_seconds, r.limit_per_hour) == (45, 0)
