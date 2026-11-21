"""Campaign modes end to end (owner, 2026-11-21: "check that every mode is created, set up and works"): a campaign is
made and started through the service, then the worker's tick is played every 30 s (end sweep, runs, dispatcher, the
sender making every send on time). Each schedule type and sender mode is checked for what it sends, from whom, and
that nothing goes out before the start or after the end."""

from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.models import AccountChat, Campaign, Chat, Post, Publication, TgAccount, User
from app.models.enums import AccountStatus, CampaignStatus, ChatType, PublicationStatus
from app.services.posting import campaigns
from app.services.posting.campaigns import TargetInput
from app.services.posting.dispatch import dispatch
from app.services.posting.planner import due_campaigns, plan_campaign

T0 = datetime(2026, 11, 21, 10, 0, tzinfo=UTC)


@pytest.fixture
async def w(db):
    """One user, accounts a1 and a2 (no hourly limits), groups g1, g2 (both accounts) and g3 (only a1), two posts."""
    user = User(email="modes@x.io")
    db.add(user)
    await db.flush()
    a1, a2 = (TgAccount(user_id=user.id, tg_user_id=i, session_enc="x", status=AccountStatus.ACTIVE,
                        max_messages_per_hour=0, max_comments_per_hour=0) for i in (1, 2))  # fmt: skip
    g1, g2, g3 = (Chat(tg_chat_id=-500 - i, type=ChatType.SUPERGROUP, title=f"g{i}") for i in (1, 2, 3))
    p1, p2 = (
        Post(user_id=user.id, text="one", entities=[], media=[]),
        Post(user_id=user.id, text="two", entities=[], media=[]),
    )
    db.add_all([a1, a2, g1, g2, g3, p1, p2])
    await db.flush()
    rights = {"send_text": True}
    db.add_all([AccountChat(account_id=a.id, chat_id=g.id, is_member=True, rights=rights)
                for a, g in ((a1, g1), (a2, g1), (a1, g2), (a2, g2), (a1, g3))])  # fmt: skip
    await db.commit()
    return type("W", (), dict(user=user, a1=a1, a2=a2, g1=g1, g2=g2, g3=g3, p1=p1, p2=p2))


async def make(db, w, **values) -> Campaign:
    values = {"pause_min_seconds": 60, "pause_max_seconds": 60, **values}
    camp = await campaigns.create_campaign(
        db, w.user.id, "modes", post_ids=[w.p1.id, w.p2.id], account_ids=[w.a1.id, w.a2.id],
        targets=[TargetInput(w.g1.id), TargetInput(w.g2.id), TargetInput(w.g3.id)], **values,
    )  # fmt: skip
    await db.commit()
    return camp


async def play(db, camp: Campaign, start: datetime, minutes: int) -> list[Publication]:
    """The worker's tick every 30 s; every send is made at its time. Returns the sends made."""
    for i in range(minutes * 2):
        now = start + timedelta(seconds=30 * i)
        await campaigns.end_expired_campaigns(db, now)
        for due in await due_campaigns(db, now):
            await plan_campaign(db, due, now)
        await dispatch(db, now)
        for pub in await db.scalars(
            select(Publication).where(Publication.status == PublicationStatus.PENDING, Publication.scheduled_at <= now)
        ):
            pub.status, pub.sent_at = PublicationStatus.SENT, now
        await db.flush()
    await db.refresh(camp)
    return list(
        await db.scalars(
            select(Publication).where(Publication.campaign_id == camp.id, Publication.status == PublicationStatus.SENT)
            .order_by(Publication.sent_at, Publication.id)
        )
    )  # fmt: skip


async def test_once_sends_one_round_at_its_time_and_finishes(db, w) -> None:
    camp = await make(db, w, schedule_type="once", run_at=T0 + timedelta(minutes=5), sender_mode="any")
    await campaigns.start_campaign(db, camp, T0)
    sent = await play(db, camp, T0, 20)
    assert sorted(p.chat_id for p in sent) == sorted([w.g1.id, w.g2.id, w.g3.id])  # each group once
    assert min(p.sent_at for p in sent) >= T0 + timedelta(minutes=5)  # not before its time
    assert camp.status == CampaignStatus.FINISHED


async def test_continuous_all_accounts_stays_between_start_and_end(db, w) -> None:
    start, end = T0 + timedelta(minutes=10), T0 + timedelta(minutes=70)
    camp = await make(db, w, schedule_type="continuous", interval_seconds=1800, sender_mode="all",
                      starts_at=start, ends_at=end)  # fmt: skip
    await campaigns.start_campaign(db, camp, T0)
    assert camp.next_run_at == start
    sent = await play(db, camp, T0, 120)
    assert sent and min(p.sent_at for p in sent) >= start and max(p.sent_at for p in sent) <= end
    pairs = Counter((p.account_id, p.chat_id) for p in sent)
    # Every account writes to all its groups (a1: 3, a2: 2), once per 30-minute gap: twice in the hour.
    assert set(pairs) == {(w.a1.id, w.g1.id), (w.a1.id, w.g2.id), (w.a1.id, w.g3.id), (w.a2.id, w.g1.id),
                          (w.a2.id, w.g2.id)}  # fmt: skip
    for key in pairs:
        times = [p.sent_at for p in sent if (p.account_id, p.chat_id) == key]
        assert all(b - a >= timedelta(minutes=30) for a, b in zip(times, times[1:], strict=False)), key
    assert camp.status == CampaignStatus.FINISHED  # stopped at its end, nothing left


async def test_cron_round_robin_alternates_accounts_and_keeps_the_time_zone(db, w) -> None:
    # Every 20 minutes, Kyiv time (UTC+2 in November): the runs come at :00, :20, :40 of UTC as well.
    camp = await make(db, w, schedule_type="cron", cron="*/20 * * * *", timezone="Europe/Kyiv",
                      sender_mode="round_robin", ends_at=T0 + timedelta(minutes=50))  # fmt: skip
    await campaigns.start_campaign(db, camp, T0 - timedelta(seconds=1))
    assert camp.next_run_at == T0
    sent = await play(db, camp, T0, 90)
    in_g1 = [p.account_id for p in sent if p.chat_id == w.g1.id]
    assert len(in_g1) == 3 and in_g1[0] != in_g1[1] and in_g1[1] != in_g1[2]  # runs at :00, :20, :40, by turns
    assert {p.account_id for p in sent if p.chat_id == w.g3.id} == {w.a1.id}  # only a1 is in g3
    assert max(p.sent_at for p in sent) <= T0 + timedelta(minutes=50) and camp.status == CampaignStatus.FINISHED


async def test_fixed_sender_writes_only_from_the_chosen_account(db, w) -> None:
    camp = await campaigns.create_campaign(
        db, w.user.id, "fixed", post_ids=[w.p1.id], account_ids=[w.a1.id, w.a2.id], sender_mode="fixed",
        allow_fallback=False, schedule_type="once", run_at=T0, pause_min_seconds=60, pause_max_seconds=60,
        targets=[TargetInput(w.g1.id, account_id=w.a2.id), TargetInput(w.g2.id, account_id=w.a1.id)],
    )  # fmt: skip
    await db.commit()
    await campaigns.start_campaign(db, camp, T0)
    sent = await play(db, camp, T0, 10)
    assert sorted((p.chat_id, p.account_id) for p in sent) == sorted([(w.g1.id, w.a2.id), (w.g2.id, w.a1.id)])


async def test_editing_the_end_of_a_running_campaign_takes_effect(db, w, monkeypatch) -> None:
    camp = await make(db, w, schedule_type="continuous", interval_seconds=600, sender_mode="any")
    await campaigns.start_campaign(db, camp, T0)
    await play(db, camp, T0, 5)
    monkeypatch.setattr(campaigns, "_now", lambda: T0 + timedelta(minutes=5))  # the edit is made at that moment
    await campaigns.update_campaign(db, camp, ends_at=T0 + timedelta(minutes=8))
    await db.commit()
    sent = await play(db, camp, T0 + timedelta(minutes=5), 30)
    assert max(p.sent_at for p in sent) <= T0 + timedelta(minutes=8) and camp.status == CampaignStatus.FINISHED
