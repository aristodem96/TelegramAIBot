from datetime import timedelta

from sqlalchemy import select

from app.models import Campaign, Publication, TgAccount
from app.models.enums import PublicationStatus, SenderMode, TargetMode
from app.services.posting import limits
from app.services.posting.planner import plan_campaign, send_interval
from tests.test_planner import NOW, seed


def add_sent(db, camp, account, chat, minutes_ago, status=PublicationStatus.SENT):
    db.add(Publication(user_id=camp.user_id, campaign_id=camp.id, account_id=account.id, chat_id=chat.id, post_id=1,
                       status=status, scheduled_at=NOW, sent_at=NOW - timedelta(minutes=minutes_ago)
                       if status == PublicationStatus.SENT else None,
                       created_at=NOW - timedelta(minutes=minutes_ago)))  # fmt: skip


def test_limits_for_account_and_defaults(monkeypatch) -> None:
    settings = limits.get_settings()
    monkeypatch.setattr(settings, "tg_max_messages_per_hour", 30)
    monkeypatch.setattr(settings, "tg_max_comments_per_day", 120)
    account = TgAccount(id=1, max_messages_per_day=50, max_comments_per_hour=0)
    assert limits.limits_for(account, limits.MESSAGE) == limits.Limits(30, 50)  # own day value, default hour
    assert limits.limits_for(account, limits.COMMENT).per_hour == 0  # 0 = no limit
    assert limits.within(limits.Limits(0, 0), limits.Used(1000, 1000))
    assert not limits.within(limits.Limits(2, 0), limits.Used(2, 2))


def test_send_interval_respects_account_interval() -> None:
    camp = Campaign(pause_min_seconds=30, pause_max_seconds=40)
    assert 30 <= send_interval(camp) <= 40
    assert send_interval(camp, account=TgAccount(send_interval_seconds=120)) == 120  # account is slower
    assert 30 <= send_interval(camp, account=TgAccount(send_interval_seconds=10)) <= 40  # campaign is slower
    assert send_interval(None, account=TgAccount(send_interval_seconds=120)) == 120
    assert send_interval(None, account=TgAccount()) is None


async def test_usage_counts_messages_and_comments(db) -> None:
    camp, (a1, a2), (g, ch), _ = await seed(db, target_mode=TargetMode.MIXED)
    add_sent(db, camp, a1, g, 10)
    add_sent(db, camp, a1, g, 120)
    add_sent(db, camp, a1, ch, 30)
    add_sent(db, camp, a1, g, 60 * 30)  # older than a day
    add_sent(db, camp, a1, g, 5, status=PublicationStatus.PENDING)
    await db.commit()
    sent_only = await limits.usage(db, [a1.id, a2.id], NOW, include_planned=False)
    assert sent_only[(a1.id, limits.MESSAGE)] == limits.Used(hour=1, day=2)
    assert sent_only[(a1.id, limits.COMMENT)] == limits.Used(hour=1, day=1)
    planned = await limits.usage(db, [a1.id], NOW, include_planned=True)
    assert planned[(a1.id, limits.MESSAGE)] == limits.Used(hour=2, day=3)


async def test_planner_moves_to_free_account_or_skips(db) -> None:
    camp, (a1, a2), (g, ch), _ = await seed(db, sender_mode=SenderMode.ANY, target_mode=TargetMode.GROUPS)
    a1.max_messages_per_hour = 1
    add_sent(db, camp, a1, g, 10)
    await db.commit()
    r = await plan_campaign(db, camp, NOW)
    pub = (await db.scalars(select(Publication).where(Publication.status == PublicationStatus.PENDING))).one()
    assert r.created == 1 and pub.account_id == a2.id  # a1 is at its hourly limit -> a2 writes

    a2.max_messages_per_day = 1  # a2 now has one planned publication -> also full
    await db.commit()
    r = await plan_campaign(db, camp, NOW + timedelta(minutes=1))
    assert r.created == 0 and r.skipped == [(g.id, "ACCOUNT_LIMIT")]


async def test_planner_spreads_sends_by_account_interval(db) -> None:
    camp, (a1, a2), _, _ = await seed(db, sender_mode=SenderMode.ANY, target_mode=TargetMode.MIXED)
    a1.send_interval_seconds = 120
    a2.status = a2.status.__class__.DEAD
    await db.commit()
    await plan_campaign(db, camp, NOW)
    pubs = list(await db.scalars(select(Publication).order_by(Publication.id)))
    assert [p.scheduled_at - NOW for p in pubs] == [timedelta(0), timedelta(seconds=120)]


async def test_publisher_waits_when_limit_reached(db) -> None:
    from datetime import UTC, datetime

    from app.services.telegram.publisher import Publisher

    camp, (a1, _), (g, _), (p1, _) = await seed(db)
    a1.max_messages_per_hour = 1
    now = datetime.now(UTC)  # the publisher checks against the real clock
    db.add(Publication(user_id=camp.user_id, campaign_id=camp.id, account_id=a1.id, chat_id=g.id, post_id=p1.id,
                       status=PublicationStatus.SENT, scheduled_at=now,
                       sent_at=now - timedelta(minutes=20)))  # fmt: skip
    pub = Publication(user_id=camp.user_id, campaign_id=camp.id, account_id=a1.id, chat_id=g.id, post_id=p1.id,
                      status=PublicationStatus.PENDING, scheduled_at=now)  # fmt: skip
    db.add(pub)
    await db.commit()
    outcome = await Publisher(db).publish(pub.id, client=object())  # never reaches Telegram
    assert outcome.status == PublicationStatus.RETRY and outcome.code == "ACCOUNT_LIMIT"
    wait = outcome.retry_at - datetime.now(UTC)
    assert timedelta(minutes=39) < wait < timedelta(minutes=41)  # the send 20 min ago leaves the hour window


async def test_publisher_never_sends_a_publication_skipped_while_it_waited(db) -> None:
    """The job waits for the account's pause with the row loaded earlier; stopping the campaign meanwhile skips the row.
    The publisher reads it fresh after the wait and must not send (it used to: only SENT was checked)."""
    from app.services.posting.campaigns import stop_campaign
    from app.services.telegram.publisher import Publisher

    camp, _, _, _ = await seed(db)
    await plan_campaign(db, camp, NOW)
    await db.commit()
    pub = (await db.scalars(select(Publication))).first()
    await stop_campaign(db, camp)
    await db.commit()
    await db.refresh(pub)
    assert pub.status == PublicationStatus.SKIPPED and pub.error_code == "CAMPAIGN_STOPPED"

    outcome = await Publisher(db).publish(pub.id, client=object())  # any use of the client would raise
    assert outcome.status == PublicationStatus.SKIPPED and outcome.code == "CAMPAIGN_STOPPED"
    await db.refresh(pub)
    assert pub.attempts == 0 and pub.status == PublicationStatus.SKIPPED and pub.sent_at is None
