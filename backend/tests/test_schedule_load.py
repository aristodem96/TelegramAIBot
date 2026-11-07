"""A schedule that starts runs faster than the accounts can send them would pile sends up in a queue: it is refused."""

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
from app.services.posting.campaigns import CampaignError, TargetInput
from app.services.posting.planner import BACKLOG_GRACE, plan_campaign
from app.services.posting.schedule import shortest_gap_seconds

NOW = datetime.now(UTC).replace(microsecond=0)


@pytest.fixture
async def w(db):
    """User A: accounts a1, a2; four groups both accounts are in; a post. User B: an account."""
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()
    a1, a2 = (TgAccount(user_id=a.id, tg_user_id=i, session_enc="x") for i in (1, 2))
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


async def too_dense(db, w, **kw) -> dict:
    with pytest.raises(CampaignError) as exc:
        await make(db, w, **kw)
    assert exc.value.code == "SCHEDULE_TOO_DENSE"
    return exc.value.params


# --- the rule ---------------------------------------------------------------------------------------------------------


async def test_default_pause_fits_a_few_chats_into_30_seconds(db, w):
    await make(db, w, accounts=1, chats=4, interval=30)  # 4 sends x 5 s pause = 20 s <= 30 s


async def test_a_pause_longer_than_the_interval_is_refused_with_the_numbers(db, w):
    params = await too_dense(db, w, accounts=1, chats=1, interval=30, pause_min_seconds=40, pause_max_seconds=60)
    assert params == {
        "required_seconds": 60,
        "current_seconds": 30,
        "sends_per_account": 1,
        "pause_seconds": 60,
        "account_id": w.a1.id,
    }
    await make(db, w, accounts=1, chats=1, interval=60, pause_min_seconds=40, pause_max_seconds=60)  # exactly enough


async def test_many_chats_for_one_account_need_a_longer_interval(db, w):
    params = await too_dense(db, w, accounts=1, chats=4, interval=30, pause_max_seconds=10)
    assert (params["required_seconds"], params["sends_per_account"]) == (40, 4)


async def test_more_accounts_share_the_chats_so_the_same_schedule_fits(db, w):
    await make(db, w, accounts=2, chats=4, interval=30, pause_max_seconds=10)  # 2 sends each: 20 s


async def test_the_accounts_own_interval_counts(db, w):
    w.a1.send_interval_seconds = 120
    await db.commit()
    params = await too_dense(db, w, accounts=1, chats=1, interval=60)
    assert params["required_seconds"] == 120 and params["pause_seconds"] == 120


async def test_idle_activity_default_pause_counts(db, w):
    params = await too_dense(db, w, accounts=1, chats=1, interval=30, idle_activity=True)
    assert params["pause_seconds"] == 40  # the default activity pause is 30-40 s


async def test_fixed_senders_are_counted_exactly(db, w):
    targets = [TargetInput(g.id, account_id=w.a1.id) for g in w.groups[:3]]
    with pytest.raises(CampaignError) as exc:
        await campaigns.create_campaign(
            db, w.a.id, "Fixed", account_ids=[w.a1.id, w.a2.id], targets=targets, sender_mode="fixed",
            schedule_type="interval", interval_seconds=30, pause_max_seconds=15,
        )  # fmt: skip
    assert exc.value.params["sends_per_account"] == 3 and exc.value.params["required_seconds"] == 45


async def test_a_dead_account_does_not_count_but_a_paused_one_does(db, w):
    w.a2.status = AccountStatus.DEAD
    await db.commit()
    await too_dense(db, w, accounts=2, chats=4, interval=30, pause_max_seconds=10)  # only a1 can send: 4 x 10 s
    w.a2.status = AccountStatus.PAUSED  # a pause passes: the schedule is still judged by both accounts
    await db.commit()
    await make(db, w, accounts=2, chats=4, interval=30, pause_max_seconds=10)


async def test_one_time_campaigns_and_drafts_without_targets_are_not_checked(db, w):
    await campaigns.create_campaign(
        db, w.a.id, "Once", account_ids=[w.a1.id], targets=[TargetInput(g.id) for g in w.groups],
        schedule_type="once", pause_max_seconds=600,
    )  # fmt: skip
    await campaigns.create_campaign(
        db, w.a.id, "Empty", schedule_type="interval", interval_seconds=30, pause_max_seconds=600
    )


async def test_cron_is_judged_by_its_shortest_gap(db, w):
    with pytest.raises(CampaignError) as exc:
        await campaigns.create_campaign(
            db, w.a.id, "Cron", account_ids=[w.a1.id], targets=[TargetInput(w.groups[0].id)],
            schedule_type="cron", cron="* * * * *", pause_max_seconds=90,
        )  # fmt: skip
    assert exc.value.code == "SCHEDULE_TOO_DENSE" and exc.value.params["current_seconds"] == 60
    await campaigns.create_campaign(
        db, w.a.id, "Daily", account_ids=[w.a1.id], targets=[TargetInput(w.groups[0].id)],
        schedule_type="cron", cron="0 9 * * *", pause_max_seconds=90,
    )  # fmt: skip


def test_shortest_gap_of_a_schedule() -> None:
    kw = dict(timezone="UTC", now=datetime(2026, 11, 2, 12, 0, tzinfo=UTC))  # a Monday
    assert shortest_gap_seconds(ScheduleType.INTERVAL, interval_seconds=45) == 45
    assert shortest_gap_seconds(ScheduleType.CRON, cron="* * * * *", **kw) == 60
    assert shortest_gap_seconds(ScheduleType.CRON, cron="0 9,18 * * 1-5", **kw) == 9 * 3600
    assert shortest_gap_seconds(ScheduleType.CRON, cron="0 9 * * 1", **kw) == 7 * 86400
    assert shortest_gap_seconds(ScheduleType.ONCE) is None


# --- when it is checked -----------------------------------------------------------------------------------------------


async def test_editing_the_pace_is_checked_but_renaming_is_not(db, w):
    c = await make(db, w, accounts=1, chats=1, interval=60)
    await db.commit()
    with pytest.raises(CampaignError) as exc:
        await campaigns.update_campaign(db, c, pause_max_seconds=120)
    assert exc.value.code == "SCHEDULE_TOO_DENSE"
    await db.rollback()
    c.pause_max_seconds = 120  # a campaign saved before the rule existed: renaming must still work
    await campaigns.update_campaign(db, c, name="Renamed")
    assert c.name == "Renamed"
    with pytest.raises(CampaignError):
        await campaigns.update_campaign(db, c, interval_seconds=30)  # touching the schedule checks it again


async def test_start_checks_again_after_the_chats_changed(db, w):
    c = await make(db, w, accounts=2, chats=4, interval=30, pause_max_seconds=10)
    await db.commit()
    await db.execute(
        AccountChat.__table__.update().where(AccountChat.account_id == w.a2.id).values(is_excluded=True)
    )  # a2 may no longer write anywhere: a1 would have all 4 sends (40 s > 30 s)
    await db.commit()
    with pytest.raises(CampaignError) as exc:
        await campaigns.start_campaign(db, c, NOW)
    assert exc.value.code == "SCHEDULE_TOO_DENSE"
    assert c.status == CampaignStatus.DRAFT


# --- planner: an account that fell behind gets nothing more -----------------------------------------------------------


async def test_planner_skips_targets_of_an_overdue_account_and_uses_the_other(db, w):
    c = await make(db, w, accounts=2, chats=1, interval=300)
    await db.commit()
    db.add(  # a1 still has a send planned long ago
        Publication(user_id=w.a.id, campaign_id=c.id, account_id=w.a1.id, chat_id=w.groups[0].id, post_id=w.post.id,
                    status=PublicationStatus.PENDING, scheduled_at=NOW - BACKLOG_GRACE - timedelta(seconds=5))
    )  # fmt: skip
    await db.commit()
    result = await plan_campaign(db, c, NOW)
    pubs = list(await db.scalars(select(Publication).where(Publication.id != 0).order_by(Publication.id)))
    assert result.created == 1 and result.skipped == []
    assert pubs[-1].account_id == w.a2.id  # a1 is behind: the new send goes to a2


async def test_planner_skips_the_run_when_every_account_is_behind(db, w):
    c = await make(db, w, accounts=1, chats=1, interval=300)
    await db.commit()
    db.add(
        Publication(user_id=w.a.id, campaign_id=c.id, account_id=w.a1.id, chat_id=w.groups[0].id, post_id=w.post.id,
                    status=PublicationStatus.PENDING, scheduled_at=NOW - BACKLOG_GRACE - timedelta(seconds=5))
    )  # fmt: skip
    await db.commit()
    result = await plan_campaign(db, c, NOW)
    assert result.created == 0 and result.skipped == [(w.groups[0].id, "RUN_BACKLOG")]
    assert len(list(await db.scalars(select(Publication)))) == 1  # nothing piled up
    # A send that is only a little late, or one waiting by design (RETRY), is not a backlog.
    pub = (await db.scalars(select(Publication))).one()
    pub.scheduled_at = NOW - timedelta(seconds=10)
    await db.commit()
    assert (await plan_campaign(db, c, NOW)).created == 1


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
        "ok": False, "repeating": True, "required_seconds": 40, "current_seconds": 30, "sends_per_account": 4,
        "pause_seconds": 10, "account_id": w.a1.id, "account_name": f"#{w.a1.id}",
    }  # fmt: skip
    ok = (
        await client.post("/api/v1/campaigns/schedule-check", json=draft(w, interval_seconds=40), headers=auth(w.a))
    ).json()
    assert ok["ok"] is True and ok["required_seconds"] == 40
    assert (await db.scalar(select(Campaign.id))) is None  # nothing was saved


async def test_schedule_check_of_a_one_time_campaign_and_of_foreign_accounts(db, w, client):
    once = (
        await client.post("/api/v1/campaigns/schedule-check", json=draft(w, schedule_type="once"), headers=auth(w.a))
    ).json()
    assert once["ok"] is True and once["repeating"] is False
    foreign = draft(w, account_ids=[w.b1.id])  # another user's account is ignored: no senders, nothing to count
    r = (await client.post("/api/v1/campaigns/schedule-check", json=foreign, headers=auth(w.a))).json()
    assert r["ok"] is True and r["sends_per_account"] == 0 and r["account_name"] is None
    assert (await client.post("/api/v1/campaigns/schedule-check", json=draft(w))).status_code == 401


async def test_the_api_refuses_to_save_a_dense_schedule(db, w, client):
    body = {"name": "Dense", **draft(w), "post_ids": [w.post.id]}
    r = await client.post("/api/v1/campaigns", json=body, headers=auth(w.a))
    assert r.status_code == 422 and r.json()["code"] == "SCHEDULE_TOO_DENSE"
    assert r.json()["params"]["required_seconds"] == 40
    assert (await db.scalar(select(Campaign.id))) is None
