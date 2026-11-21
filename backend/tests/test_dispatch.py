"""Live sending (ADR-040): a run marks chats due, the dispatcher hands them to free accounts at their pace, the hourly
limit spreads sends evenly, nothing is dropped for a limit, campaigns sharing an account take turns, and the
continuous mode where every account writes to all its chats with a gap per chat."""

from datetime import timedelta

from sqlalchemy import func, select

from app.models import (
    AccountChat,
    Campaign,
    CampaignAccount,
    CampaignDue,
    CampaignPost,
    CampaignTarget,
    Chat,
    Publication,
)
from app.models.enums import AccountStatus, CampaignStatus, ChatType, PublicationStatus, ScheduleType, SenderMode
from app.services.posting import campaigns as service
from app.services.posting.dispatch import dispatch
from app.services.posting.planner import plan_campaign, send_interval
from tests.test_planner import NOW, pubs_of, run, seed


async def add_groups(db, camp, accounts, n: int, start: int = 0) -> list[Chat]:
    chats = [Chat(tg_chat_id=-7000 - start - i, type=ChatType.SUPERGROUP, title=f"x{start + i}") for i in range(n)]
    db.add_all(chats)
    await db.flush()
    db.add_all([CampaignTarget(campaign_id=camp.id, chat_id=c.id) for c in chats])
    db.add_all([AccountChat(account_id=a.id, chat_id=c.id, is_member=True) for a in accounts for c in chats])
    await db.commit()
    await db.refresh(camp, ["targets"])
    return chats


async def dues(db) -> int:
    return await db.scalar(select(func.count()).select_from(CampaignDue))


async def tick_until(db, camp, start, minutes: int, *, send: bool = True) -> None:
    """Ticks every 30 s; the worker sends what is due (instantly)."""
    for i in range(minutes * 2):
        now = start + timedelta(seconds=30 * i)
        if camp.next_run_at is not None and camp.next_run_at <= now:
            await plan_campaign(db, camp, now)
        await dispatch(db, now)
        if send:
            for pub in await db.scalars(
                select(Publication).where(
                    Publication.status == PublicationStatus.PENDING, Publication.scheduled_at <= now
                )  # fmt: skip
            ):
                pub.status, pub.sent_at = PublicationStatus.SENT, pub.scheduled_at
        await db.flush()


async def test_the_hourly_limit_spreads_sends_evenly_and_drops_nothing(db) -> None:
    camp, (a1, a2), _, _ = await seed(db, sender_mode=SenderMode.ANY)
    a2.status = AccountStatus.DEAD
    a1.max_messages_per_hour = 30  # one send per 2 min
    camp.interval_seconds = 6 * 3600  # one round in this test
    await add_groups(db, camp, [a1], 59)  # + the seed's group = 60 chats
    r = await run(db, camp, NOW)
    assert r.created == 60 and r.skipped == []
    await tick_until(db, camp, NOW, 120)
    pubs = await pubs_of(db)
    assert len(pubs) == 60 and await dues(db) == 0  # everything sent in 2 hours, nothing dropped
    gaps = {(b.scheduled_at - a.scheduled_at).total_seconds() for a, b in zip(pubs, pubs[1:], strict=False)}
    assert min(gaps) >= 120  # evenly: no burst of 30 and a long wait
    for pub in pubs:  # never more than 30 in any hour
        assert sum(1 for p in pubs if pub.scheduled_at - timedelta(hours=1) < p.scheduled_at <= pub.scheduled_at) <= 30


async def test_the_daily_limit_holds_chats_until_the_window_frees(db) -> None:
    camp, (a1, a2), (g, _), _ = await seed(db)
    a2.status = AccountStatus.DEAD
    a1.max_messages_per_day = 1
    db.add(Publication(user_id=camp.user_id, campaign_id=None, account_id=a1.id, chat_id=g.id, post_id=1,
                       status=PublicationStatus.SENT, scheduled_at=NOW, sent_at=NOW - timedelta(hours=23)))  # fmt: skip
    await db.commit()
    r = await run(db, camp, NOW)
    assert r.created == 1 and await pubs_of(db) != [] and len(await pubs_of(db)) == 1  # only the old one
    assert await dues(db) == 1  # the chat waits, it is not dropped
    await dispatch(db, NOW + timedelta(hours=1, minutes=1))  # the old send left the day window
    assert len(await pubs_of(db)) == 2 and await dues(db) == 0


async def test_campaigns_sharing_an_account_take_turns(db) -> None:
    camp, (a1, a2), _, (p1, _) = await seed(db, sender_mode=SenderMode.ANY)
    a2.status = AccountStatus.DEAD
    await add_groups(db, camp, [a1], 9)
    other = Campaign(user_id=camp.user_id, name="b", status=CampaignStatus.ACTIVE, schedule_type=ScheduleType.ONCE,
                     run_at=NOW, next_run_at=NOW)  # fmt: skip
    db.add(other)
    await db.flush()
    db.add_all(
        [CampaignPost(campaign_id=other.id, post_id=p1.id), CampaignAccount(campaign_id=other.id, account_id=a1.id)]
    )
    await db.commit()
    await db.refresh(other, ["posts", "accounts", "targets"])
    await add_groups(db, other, [a1], 3, start=100)
    await plan_campaign(db, camp, NOW)
    await plan_campaign(db, other, NOW)
    await tick_until(db, camp, NOW, 1)  # 2 ticks, 5 s pace: 12 sends fit, campaigns alternate
    order = [p.campaign_id for p in await pubs_of(db)][:6]
    assert order == [camp.id, other.id] * 3  # the second campaign is not stuck behind the first one's round


async def test_fixed_sender_waits_for_its_account(db) -> None:
    camp, (a1, a2), (g, _), _ = await seed(db, sender_mode=SenderMode.FIXED)
    camp.targets[0].account_id = a2.id
    a2.paused_until = NOW + timedelta(minutes=10)
    r = await run(db, camp, NOW)
    assert r.created == 1 and await pubs_of(db) == []  # a1 is free, but the chat belongs to a2
    await dispatch(db, NOW + timedelta(minutes=11))
    assert [p.account_id for p in await pubs_of(db)] == [a2.id]


async def test_an_account_behind_its_schedule_gets_nothing_new(db) -> None:
    camp, (a1, a2), _, _ = await seed(db, sender_mode=SenderMode.ANY)
    a2.status = AccountStatus.DEAD
    await add_groups(db, camp, [a1], 5)
    await run(db, camp, NOW)
    first = len(await pubs_of(db))
    await dispatch(db, NOW + timedelta(minutes=5))  # nothing was sent: its sends are long overdue
    assert len(await pubs_of(db)) == first


async def test_pause_keeps_the_round_and_resume_goes_on_stop_clears_it(db) -> None:
    camp, (a1, a2), _, _ = await seed(db, sender_mode=SenderMode.ANY)
    a2.status = AccountStatus.DEAD
    camp.schedule_type, camp.run_at, camp.next_run_at = ScheduleType.ONCE, NOW, NOW
    camp.pause_min_seconds = camp.pause_max_seconds = 60
    await add_groups(db, camp, [a1], 3)
    await run(db, camp, NOW)
    assert len(await pubs_of(db)) == 1 and await dues(db) == 3
    await service.pause_campaign(db, camp)
    assert await dues(db) == 4  # the send handed out but not made is back in the round, not lost
    await dispatch(db, NOW + timedelta(minutes=5))
    assert await dues(db) == 4  # a paused campaign gets nothing, its chats stay due
    await service.start_campaign(db, camp, NOW + timedelta(minutes=6))  # resumed after its only run
    assert camp.status == CampaignStatus.ACTIVE and camp.next_run_at is None
    await dispatch(db, NOW + timedelta(minutes=6))
    assert await dues(db) == 3
    await service.stop_campaign(db, camp)
    assert await dues(db) == 0


async def test_a_chat_removed_from_the_campaign_is_dropped(db) -> None:
    camp, (a1, a2), _, _ = await seed(db)
    a2.status = AccountStatus.DEAD
    chats = await add_groups(db, camp, [a1], 2)
    camp.pause_min_seconds = camp.pause_max_seconds = 600
    await run(db, camp, NOW)
    assert await dues(db) == 2
    for target in camp.targets:
        if target.chat_id == chats[0].id:
            target.enabled = False
    await db.flush()
    await dispatch(db, NOW + timedelta(minutes=10))
    assert await dues(db) == 0 and chats[0].id not in {p.chat_id for p in await pubs_of(db)}


def test_the_pool_pause_follows_the_hourly_limit() -> None:
    from app.models import TgAccount

    camp = Campaign(pause_min_seconds=20, pause_max_seconds=30)
    limited = TgAccount(max_messages_per_hour=30, max_comments_per_hour=10)
    assert send_interval(camp, account=limited, kind="message") == 120
    assert send_interval(camp, account=limited, kind="comment") == 360
    assert 20 <= send_interval(camp, account=TgAccount(max_messages_per_hour=0), kind="message") <= 30
    assert 20 <= send_interval(camp, account=limited) <= 30  # no kind (not a campaign send): no floor


# ---- continuous mode ----


async def continuous(db, gap_minutes: int, pause: int, sender_mode=SenderMode.ALL):
    camp, (a1, a2), (g, _), _ = await seed(db, sender_mode=sender_mode)
    camp.schedule_type, camp.interval_seconds = ScheduleType.CONTINUOUS, gap_minutes * 60
    camp.pause_min_seconds = camp.pause_max_seconds = pause
    camp.next_run_at = NOW
    await db.commit()
    return camp, (a1, a2), g


async def test_continuous_every_account_writes_to_all_its_chats_at_its_pace(db) -> None:
    camp, (a1, a2), g = await continuous(db, gap_minutes=60, pause=45)
    chats = await add_groups(db, camp, [a1], 2)  # a1: 3 groups, a2: only the seed's group
    await tick_until(db, camp, NOW, 5)
    pubs = await pubs_of(db)
    assert sorted((p.account_id, p.chat_id) for p in pubs) == sorted(
        [(a1.id, g.id), (a1.id, chats[0].id), (a1.id, chats[1].id), (a2.id, g.id)]
    )  # every account to all its groups: the shared group gets a post from each
    a1_times = [p.scheduled_at for p in pubs if p.account_id == a1.id]
    assert [(b - a).total_seconds() for a, b in zip(a1_times, a1_times[1:], strict=False)] == [45, 45]


async def test_continuous_keeps_the_gap_per_chat_and_goes_on(db) -> None:
    camp, (a1, a2), g = await continuous(db, gap_minutes=10, pause=30)
    a2.status = AccountStatus.DEAD
    await db.commit()
    await tick_until(db, camp, NOW, 35)
    times = [p.scheduled_at for p in await pubs_of(db)]
    assert len(times) == 4  # at 0, 10, 20, 30 min: a post per gap, not every pause
    assert all((b - a) >= timedelta(minutes=10) for a, b in zip(times, times[1:], strict=False))
    assert camp.status == CampaignStatus.ACTIVE


async def test_continuous_rotates_posts_send_by_send(db) -> None:
    camp, (a1, a2), g = await continuous(db, gap_minutes=60, pause=5)
    a2.status = AccountStatus.DEAD
    await add_groups(db, camp, [a1], 3)
    await tick_until(db, camp, NOW, 1)
    posts = [p.post_id for p in await pubs_of(db)]
    assert len(posts) == 4 and len(set(posts)) == 2  # both posts are used, not one for everything


async def test_continuous_with_one_account_per_group(db) -> None:
    camp, (a1, a2), g = await continuous(db, gap_minutes=10, pause=30, sender_mode=SenderMode.ROUND_ROBIN)
    await tick_until(db, camp, NOW, 25)
    pubs = await pubs_of(db)
    assert [p.chat_id for p in pubs] == [g.id] * 3  # the shared group: one post per gap, not one from each account
    assert [p.account_id for p in pubs] == [a1.id, a2.id, a1.id]  # the accounts take turns
    times = [p.scheduled_at for p in pubs]
    assert all((b - a) >= timedelta(minutes=10) for a, b in zip(times, times[1:], strict=False))


async def test_an_interval_campaign_is_saved_as_continuous(db) -> None:
    camp, *_ = await seed(db)
    await service.update_campaign(db, camp, schedule_type="interval", interval_seconds=600)
    assert camp.schedule_type == ScheduleType.CONTINUOUS and camp.interval_seconds == 600
    assert camp.sender_mode == SenderMode.ROUND_ROBIN  # one account per group, as before


async def test_the_pool_pause_and_the_dispatcher_use_the_owner_defaults(db) -> None:
    from app.services.settings import ACCOUNT_LIMITS, account_limits, set_setting

    camp, (a1, a2), _, _ = await seed(db, sender_mode=SenderMode.ANY)
    a2.status = AccountStatus.DEAD
    a1.max_messages_per_hour = None  # no own limit
    await set_setting(db, ACCOUNT_LIMITS, {"tg_max_messages_per_hour": 60}, None)  # one a minute
    await add_groups(db, camp, [a1], 2)
    defaults = await account_limits(db)
    assert send_interval(camp, account=a1, kind="message", defaults=defaults) == 60
    await run(db, camp, NOW)
    await dispatch(db, NOW + timedelta(seconds=30))
    times = [p.scheduled_at - NOW for p in await pubs_of(db)]
    assert times == [timedelta(0), timedelta(seconds=60)]


async def test_a_blocked_account_hands_its_queued_sends_to_another(db) -> None:
    from app.services.posting.campaigns import hand_over_account_sends

    camp, (a1, a2), (g, _), _ = await seed(db, sender_mode=SenderMode.FIXED)
    await run(db, camp, NOW)  # FIXED without a fixed account: the least loaded, a1
    pub = (await pubs_of(db))[0]
    assert pub.account_id == a1.id
    a1.status, a1.paused_until = AccountStatus.PAUSED, NOW + timedelta(days=7)  # SpamBot: blocked
    assert await hand_over_account_sends(db, a1.id, "TG_BLOCKED") == 1
    assert (pub.status, pub.error_code) == (PublicationStatus.SKIPPED, "TG_BLOCKED")
    await dispatch(db, NOW + timedelta(minutes=1))
    assert [p.account_id for p in await pubs_of(db)] == [a1.id, a2.id]  # the chat is not stuck for a week


# ---- the end time stops a campaign at once (2026-11-21: sends kept going after it) ----


async def test_the_end_time_stops_the_round_and_the_queue_at_once(db) -> None:
    camp, (a1, _a2), _ = await continuous(db, gap_minutes=60, pause=300)
    await add_groups(db, camp, [a1], 10)  # many chats, a slow pace: the round lasts long past the end
    camp.ends_at = NOW + timedelta(minutes=10)
    await db.commit()
    await tick_until(db, camp, NOW, 9)  # before the end: sends go out as usual
    sent_before = len([p for p in await pubs_of(db) if p.status == PublicationStatus.SENT])
    assert sent_before >= 2 and await dues(db) > 0

    end = NOW + timedelta(minutes=10)
    assert await service.end_expired_campaigns(db, end) == [camp.id]  # the worker does it every tick
    assert camp.status == CampaignStatus.FINISHED and camp.next_run_at is None and await dues(db) == 0
    left = [p for p in await pubs_of(db) if p.status in (PublicationStatus.PENDING, PublicationStatus.RETRY)]
    assert left == []  # what was handed out but not sent is skipped
    assert {p.error_code for p in await pubs_of(db) if p.status == PublicationStatus.SKIPPED} <= {"CAMPAIGN_ENDED"}
    await tick_until(db, camp, end, 30)
    assert len([p for p in await pubs_of(db) if p.status == PublicationStatus.SENT]) == sent_before  # nothing more


async def test_the_dispatcher_hands_out_nothing_after_the_end(db) -> None:
    camp, (a1, _a2), _ = await continuous(db, gap_minutes=60, pause=300)
    await add_groups(db, camp, [a1], 5)
    camp.ends_at = NOW + timedelta(minutes=1)
    await db.commit()
    await plan_campaign(db, camp, NOW)
    waiting = await dues(db)
    await dispatch(db, NOW + timedelta(minutes=2))  # even if the end sweep has not run yet
    assert await dues(db) == waiting and await pubs_of(db) == []


async def test_a_campaign_past_its_end_cannot_be_resumed(db) -> None:
    camp, (a1, _a2), _ = await continuous(db, gap_minutes=60, pause=60)
    await add_groups(db, camp, [a1], 2)
    camp.ends_at = NOW + timedelta(minutes=5)
    await plan_campaign(db, camp, NOW)
    await service.pause_campaign(db, camp)
    try:
        await service.start_campaign(db, camp, NOW + timedelta(minutes=6))
        raise AssertionError("resumed past its end")
    except service.CampaignError as exc:
        assert exc.code == "CAMPAIGN_ENDED"


# ---- a range of channel posts: a comment under each post in one run (owner, 2026-11-21) ----


async def test_a_channel_range_gives_a_comment_under_each_post_at_the_accounts_pace(db) -> None:
    from app.models.enums import TargetMode

    camp, (a1, a2), (_, ch), _ = await seed(db, sender_mode=SenderMode.ANY, target_mode=TargetMode.CHANNELS)
    a2.status = AccountStatus.DEAD
    camp.schedule_type, camp.run_at, camp.next_run_at = ScheduleType.ONCE, NOW, NOW
    camp.comment_post_offset, camp.comment_post_offset_to = 1, 3
    camp.pause_min_seconds = camp.pause_max_seconds = 90
    await db.commit()
    await plan_campaign(db, camp, NOW)
    await dispatch(db, NOW)
    pubs = sorted((p for p in await pubs_of(db) if p.chat_id == ch.id), key=lambda p: p.scheduled_at)
    assert [p.comment_offset for p in pubs] == [1, 2, 3]  # posts 1, 2 and 3, each its own send
    assert [(b.scheduled_at - a.scheduled_at).total_seconds() for a, b in zip(pubs, pubs[1:], strict=False)] == [90, 90]


async def test_a_channel_can_have_its_own_range_and_a_bad_range_is_refused(db) -> None:
    from app.services.posting.planner import comment_range

    camp, _, (_, ch), _ = await seed(db)
    target = next(t for t in camp.targets if t.chat_id == ch.id)
    camp.comment_post_offset = 2
    assert comment_range(camp, target) == (2, 2)  # no end: one post
    target.comment_post_offset, target.comment_post_offset_to = 4, 6
    assert comment_range(camp, target) == (4, 6)  # the channel's own range wins
    for first, last in ((3, 1), (1, 11)):  # backwards, and more than 10 posts in a run
        try:
            service._check_comment_range(first, last)
            raise AssertionError("accepted")
        except service.CampaignError as exc:
            assert exc.code == "COMMENT_RANGE_INVALID"
    service._check_comment_range(1, 10)  # ten posts is fine
