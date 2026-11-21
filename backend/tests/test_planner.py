from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import (
    AccountChat,
    Campaign,
    CampaignAccount,
    CampaignPost,
    CampaignTarget,
    Chat,
    Post,
    Publication,
    TgAccount,
    User,
)
from app.models.enums import (
    AccountStatus,
    CampaignStatus,
    ChatType,
    PublicationStatus,
    ScheduleType,
    SenderMode,
    TargetMode,
)
from app.services.posting import campaigns as campaign_service
from app.services.posting.dispatch import dispatch
from app.services.posting.planner import (
    choose_sender,
    fallback_publication,
    plan_campaign,
    send_interval,
    send_pause_range,
    target_allowed,
)

NOW = datetime(2026, 11, 5, 10, 0, tzinfo=UTC)


async def run(db, camp, now):
    """A tick: the campaign's run marks its chats due, the dispatcher hands them to free accounts."""
    result = await plan_campaign(db, camp, now)
    await dispatch(db, now)
    await db.flush()
    return result


async def pubs_of(db) -> list[Publication]:
    return list(await db.scalars(select(Publication).order_by(Publication.id)))


# ---- pure ----


def test_choose_sender_modes() -> None:
    assert choose_sender(SenderMode.ANY, [3, 5]) == 3
    assert choose_sender(SenderMode.ROUND_ROBIN, [3, 5, 7], last=5) == 7
    assert choose_sender(SenderMode.ROUND_ROBIN, [3, 5, 7], last=7) == 3
    assert choose_sender(SenderMode.FIXED, [3, 5], fixed=5) == 5
    assert choose_sender(SenderMode.FIXED, [3], fixed=5) == 3
    assert choose_sender(SenderMode.FIXED, [3], fixed=5, allow_fallback=False) is None
    assert choose_sender(SenderMode.ANY, []) is None


def test_choose_sender_balances_load() -> None:
    load = {3: 2, 5: 0, 7: 1}
    assert choose_sender(SenderMode.ANY, [3, 5, 7], load=load) == 5  # least loaded
    assert choose_sender(SenderMode.ROUND_ROBIN, [3, 5, 7], last=5, load=load) == 7  # rotation: 7 comes first
    assert choose_sender(SenderMode.ROUND_ROBIN, [3, 5, 7], last=7, load=load) == 5  # 3 is busier than 5
    assert choose_sender(SenderMode.FIXED, [3, 5], fixed=3, load=load) == 3  # fixed stays fixed
    assert choose_sender(SenderMode.FIXED, [3, 7], fixed=9, load=load) == 7  # fallback: least loaded


async def test_one_run_spreads_chats_over_accounts(db) -> None:
    camp, (a1, a2), (g, _), (p1, _) = await seed(db, sender_mode=SenderMode.ANY, target_mode=TargetMode.GROUPS)
    for i in range(3):  # 4 groups in total, both accounts are members
        chat = Chat(tg_chat_id=-2000 - i, type=ChatType.SUPERGROUP, title=f"G{i}")
        db.add(chat)
        await db.flush()
        for acc in (a1, a2):
            db.add(AccountChat(account_id=acc.id, chat_id=chat.id, is_member=True, rights={"send_text": True}))
        db.add(CampaignTarget(campaign_id=camp.id, chat_id=chat.id))
    await db.commit()
    await db.refresh(camp, ["targets"])
    r = await run(db, camp, NOW)
    pubs = await pubs_of(db)
    assert r.created == 4
    assert sorted(p.account_id for p in pubs) == sorted([a1.id, a1.id, a2.id, a2.id])  # 2 + 2, not 4 + 0


def test_target_mode_filter() -> None:
    assert target_allowed(TargetMode.GROUPS, ChatType.SUPERGROUP)
    assert not target_allowed(TargetMode.GROUPS, ChatType.CHANNEL)
    assert target_allowed(TargetMode.CHANNELS, ChatType.CHANNEL)
    assert not target_allowed(TargetMode.CHANNELS, ChatType.GROUP)
    assert target_allowed(TargetMode.MIXED, ChatType.CHANNEL) and target_allowed(TargetMode.MIXED, ChatType.GROUP)


# ---- with database ----


async def seed(db, *, sender_mode=SenderMode.ROUND_ROBIN, target_mode=TargetMode.GROUPS):
    user = User(email="u@x.io")
    db.add(user)
    await db.flush()
    # No hourly limit by default: the pace is the campaign's pause (limit tests set their own values).
    a1, a2 = (TgAccount(user_id=user.id, tg_user_id=i, session_enc="x", status=AccountStatus.ACTIVE,
                        max_messages_per_hour=0, max_comments_per_hour=0) for i in (1, 2))  # fmt: skip
    g = Chat(tg_chat_id=-1001, type=ChatType.SUPERGROUP, title="G")
    ch = Chat(tg_chat_id=-1002, type=ChatType.CHANNEL, title="C", linked_chat_id=-1003)
    p1 = Post(user_id=user.id, text="one", entities=[], media=[])
    p2 = Post(user_id=user.id, text="two", entities=[], media=[])
    db.add_all([a1, a2, g, ch, p1, p2])
    await db.flush()
    for acc in (a1, a2):
        for chat in (g, ch):
            db.add(
                AccountChat(
                    account_id=acc.id, chat_id=chat.id, is_member=True, is_admin=True, rights={"send_text": True}
                )
            )
    camp = Campaign(
        user_id=user.id,
        name="c",
        status=CampaignStatus.ACTIVE,
        sender_mode=sender_mode,
        target_mode=target_mode,
        schedule_type=ScheduleType.INTERVAL,
        interval_seconds=3600,
        next_run_at=NOW,
    )
    db.add(camp)
    await db.flush()
    db.add_all(
        [
            CampaignPost(campaign_id=camp.id, post_id=p1.id, position=0),
            CampaignPost(campaign_id=camp.id, post_id=p2.id, position=1),
            CampaignAccount(campaign_id=camp.id, account_id=a1.id),
            CampaignAccount(campaign_id=camp.id, account_id=a2.id),
            CampaignTarget(campaign_id=camp.id, chat_id=g.id),
            CampaignTarget(campaign_id=camp.id, chat_id=ch.id),
        ]
    )
    await db.commit()
    await db.refresh(camp, ["posts", "accounts", "targets"])
    return camp, (a1, a2), (g, ch), (p1, p2)


async def mark_sent(db, at: datetime) -> None:
    """The worker sent everything planned so far."""
    for pub in await db.scalars(select(Publication).where(Publication.status == PublicationStatus.PENDING)):
        pub.status, pub.sent_at = PublicationStatus.SENT, at
    await db.flush()


async def test_plan_rotates_posts_and_senders(db) -> None:
    camp, (a1, a2), (g, _), (p1, p2) = await seed(db)
    r1 = await run(db, camp, NOW)
    await mark_sent(db, NOW + timedelta(seconds=5))
    r2 = await run(db, camp, NOW + timedelta(hours=1))
    await db.commit()
    assert r1.created == 1 and r2.created == 1  # channel filtered out by target_mode=groups
    pubs = await pubs_of(db)
    assert [p.post_id for p in pubs] == [p1.id, p2.id]
    assert [p.account_id for p in pubs] == [a1.id, a2.id]
    assert all(p.chat_id == g.id for p in pubs)
    assert camp.next_run_at == NOW + timedelta(hours=2)


async def test_a_paused_account_is_waited_for_and_a_dead_one_is_not_a_candidate(db) -> None:
    camp, (a1, a2), _, _ = await seed(db, sender_mode=SenderMode.ANY, target_mode=TargetMode.MIXED)
    a1.status = AccountStatus.DEAD
    a2.paused_until = NOW + timedelta(minutes=5)
    r = await run(db, camp, NOW)
    assert r.created == 2 and r.skipped == [] and await pubs_of(db) == []  # group + channel wait for a2
    a2.paused_until = None
    await dispatch(db, NOW + timedelta(minutes=6))
    assert [p.account_id for p in await pubs_of(db)] == [a2.id, a2.id]
    a2.status = AccountStatus.DEAD  # nobody can write any more
    await mark_sent(db, NOW + timedelta(minutes=7))
    r = await run(db, camp, NOW + timedelta(hours=1))
    assert r.created == 0 and {reason for _, reason in r.skipped} == {"NO_AVAILABLE_ACCOUNT"}


async def test_once_campaign_finishes_when_its_last_chat_is_sent(db) -> None:
    camp, *_ = await seed(db)
    camp.schedule_type = ScheduleType.ONCE
    camp.run_at = NOW
    await run(db, camp, NOW)
    assert camp.status == CampaignStatus.ACTIVE and camp.next_run_at is None  # still sending
    await mark_sent(db, NOW + timedelta(seconds=5))
    await dispatch(db, NOW + timedelta(seconds=30))
    assert camp.status == CampaignStatus.FINISHED


async def test_fallback_uses_another_account(db) -> None:
    camp, (a1, a2), (g, _), _ = await seed(db)
    await run(db, camp, NOW)
    await db.commit()
    failed = await db.scalar(select(Publication))
    replacement = await fallback_publication(db, failed, NOW)
    assert replacement is not None and replacement.account_id == a2.id and replacement.chat_id == g.id
    await db.commit()
    assert await fallback_publication(db, replacement, NOW) is None  # both accounts tried


async def test_non_admin_accounts_are_senders(db) -> None:
    camp, (a1, a2), _, _ = await seed(db)
    for link in await db.scalars(select(AccountChat)):
        link.is_admin = False
    r = await plan_campaign(db, camp, NOW)
    assert r.created > 0 and "NO_AVAILABLE_ACCOUNT" not in {reason for _, reason in r.skipped}


async def test_interval_counts_from_scheduled_time_and_respects_end(db) -> None:
    camp, *_ = await seed(db)
    camp.next_run_at = NOW
    await run(db, camp, NOW + timedelta(seconds=0.7))  # tick came slightly late
    assert camp.next_run_at == NOW + timedelta(hours=1)  # no drift
    await mark_sent(db, NOW + timedelta(seconds=5))
    camp.ends_at = NOW + timedelta(hours=1, seconds=30)
    r = await run(db, camp, NOW + timedelta(hours=1, minutes=1))  # picked up after ends_at, planned before
    assert r.created == 1 and camp.next_run_at is None  # runs; no next run (it would be after the end)
    # Past the end nothing of it is sent any more (owner, 2026-11-21): the worker ends it at the next tick.
    ended = await campaign_service.end_expired_campaigns(db, NOW + timedelta(hours=1, minutes=1))
    assert ended == [camp.id] and camp.status == CampaignStatus.FINISHED
    camp.status, camp.next_run_at, camp.ends_at = CampaignStatus.ACTIVE, NOW + timedelta(hours=3), NOW
    r = await plan_campaign(db, camp, NOW + timedelta(hours=3))  # planned after ends_at
    assert r.created == 0 and camp.status == CampaignStatus.FINISHED


async def test_channel_without_comments_is_not_a_target(db) -> None:
    camp, _, (_, ch), _ = await seed(db, sender_mode=SenderMode.ANY, target_mode=TargetMode.CHANNELS)
    ch.linked_chat_id = None
    r = await plan_campaign(db, camp, NOW)
    assert r.created == 0 and r.skipped == [(ch.id, "COMMENTS_DISABLED")]


def test_send_pause_range(monkeypatch) -> None:
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "tg_min_send_interval", 5.0)
    assert send_pause_range(Campaign(idle_activity=False)) == (5, 5)  # pool default
    assert send_pause_range(Campaign(idle_activity=True)) == (30, 40)  # activity defaults
    assert send_pause_range(Campaign(pause_min_seconds=50, pause_max_seconds=20)) == (20, 50)
    assert send_pause_range(Campaign(pause_min_seconds=60)) == (60, 60)
    assert send_pause_range(Campaign(pause_min_seconds=1, pause_max_seconds=3)) == (5, 5)  # never below the minimum
    assert send_interval(None) is None
    assert 20 <= send_interval(Campaign(pause_min_seconds=20, pause_max_seconds=50)) <= 50


async def test_sends_of_one_account_are_spread_by_pause(db) -> None:
    camp, (a1, a2), _, _ = await seed(db, sender_mode=SenderMode.ANY, target_mode=TargetMode.MIXED)
    camp.idle_activity, camp.pause_min_seconds, camp.pause_max_seconds = True, 30, 40
    a2.status = AccountStatus.DEAD
    r = await run(db, camp, NOW)
    assert r.created == 2 and len(await pubs_of(db)) == 1  # the 2nd send comes a pause (35 s) later: next tick
    await dispatch(db, NOW + timedelta(seconds=30))
    pubs = await pubs_of(db)
    assert [p.account_id for p in pubs] == [a1.id, a1.id]
    assert [p.scheduled_at - NOW for p in pubs] == [timedelta(0), timedelta(seconds=35)]


async def test_a_run_that_plans_nothing_keeps_the_post_order(db) -> None:
    camp, _, (g, _), (p1, p2) = await seed(db)
    await run(db, camp, NOW)
    r = await run(db, camp, NOW + timedelta(hours=1))  # the chat still waits for the first post
    assert (r.created, r.waiting, r.skipped) == (0, 1, [])
    await mark_sent(db, NOW + timedelta(hours=1, minutes=1))
    await run(db, camp, NOW + timedelta(hours=2))
    assert [p.post_id for p in await pubs_of(db)] == [p1.id, p2.id]  # the waiting run did not use up p2
