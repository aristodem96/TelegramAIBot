from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.models import AccountChat, AiTemplate, Campaign, Chat, Post, Publication, TgAccount, User
from app.models.enums import (
    CampaignAiMode,
    CampaignStatus,
    ChatType,
    PublicationStatus,
    ScheduleType,
    SenderMode,
    TargetMode,
)
from app.services.posting import campaigns
from app.services.posting.campaigns import CampaignError, TargetInput

NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)


@pytest.fixture
async def w(db):
    """User A: accounts a1, a2, chats g1 (a1, a2), g2 (a1), posts p1, p2, a template. User B: own account/chat/post."""
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()
    a1, a2 = (TgAccount(user_id=a.id, tg_user_id=i, session_enc="x") for i in (1, 2))
    b1 = TgAccount(user_id=b.id, tg_user_id=3, session_enc="x")
    g1, g2, gb = (Chat(tg_chat_id=-100 - i, type=ChatType.SUPERGROUP, title=f"g{i}") for i in (1, 2, 3))
    p1, p2 = Post(user_id=a.id, text="one"), Post(user_id=a.id, text="two")
    pb = Post(user_id=b.id, text="foreign")
    tpl = AiTemplate(user_id=a.id, name="t", task="write")
    db.add_all([a1, a2, b1, g1, g2, gb, p1, p2, pb, tpl])
    await db.flush()
    db.add_all(
        [
            AccountChat(account_id=a1.id, chat_id=g1.id),
            AccountChat(account_id=a2.id, chat_id=g1.id),
            AccountChat(account_id=a1.id, chat_id=g2.id),
            AccountChat(account_id=b1.id, chat_id=gb.id),
        ]
    )
    await db.commit()
    return type("W", (), dict(a=a, b=b, a1=a1, a2=a2, b1=b1, g1=g1, g2=g2, gb=gb, p1=p1, p2=p2, pb=pb, tpl=tpl))


async def full(db, w, **extra) -> Campaign:
    return await campaigns.create_campaign(
        db,
        w.a.id,
        "Spring",
        post_ids=[w.p2.id, w.p1.id],
        account_ids=[w.a1.id, w.a2.id],
        targets=[TargetInput(w.g1.id), {"chat_id": w.g2.id, "enabled": False}],
        schedule_type="interval",
        interval_seconds=3600,
        **extra,
    )


# --- create -----------------------------------------------------------------------------------------------------------


async def test_create_full_campaign(db, w):
    c = await full(db, w, sender_mode="round_robin", target_mode="mixed", pin=True, timezone="Europe/Kyiv")
    await db.commit()
    assert c.status == CampaignStatus.DRAFT and c.sender_mode == SenderMode.ROUND_ROBIN
    assert c.target_mode == TargetMode.MIXED and c.pin and c.timezone == "Europe/Kyiv"
    assert [cp.post_id for cp in c.posts] == [w.p2.id, w.p1.id]  # the order of the list is kept
    assert [cp.position for cp in c.posts] == [0, 1]
    assert {ca.account_id for ca in c.accounts} == {w.a1.id, w.a2.id}
    assert {(t.chat_id, t.enabled) for t in c.targets} == {(w.g1.id, True), (w.g2.id, False)}


async def test_create_has_defaults(db, w):
    c = await campaigns.create_campaign(db, w.a.id, "  Bare  ")
    assert c.name == "Bare" and c.schedule_type == ScheduleType.ONCE and c.timezone == "UTC"
    assert c.ai_mode == CampaignAiMode.OFF and c.comment_post_offset == 1 and c.allow_fallback is True


async def test_foreign_objects_are_not_found(db, w):
    for kwargs, code in (
        ({"post_ids": [w.pb.id]}, "POST_NOT_FOUND"),
        ({"account_ids": [w.b1.id]}, "ACCOUNT_NOT_FOUND"),
        ({"targets": [TargetInput(w.gb.id)]}, "CHAT_NOT_FOUND"),
        ({"activity_chat_ids": [w.gb.id]}, "CHAT_NOT_FOUND"),
        ({"ai_template_id": 99999}, "TEMPLATE_NOT_FOUND"),
    ):
        with pytest.raises(CampaignError) as exc:
            await campaigns.create_campaign(db, w.a.id, "x", **kwargs)
        assert exc.value.code == code and exc.value.kind == "not_found"


async def test_failed_create_leaves_nothing_and_keeps_other_work(db, w):
    other = Post(user_id=w.a.id, text="pending work")
    db.add(other)
    with pytest.raises(CampaignError):
        await campaigns.create_campaign(db, w.a.id, "bad", post_ids=[w.pb.id])
    await db.commit()
    assert await db.scalar(select(Campaign).where(Campaign.name == "bad")) is None
    assert other.id is not None  # the caller's unflushed work was not rolled back


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"timezone": "Mars/Base"}, "INVALID_TIMEZONE"),
        ({"schedule_type": "cron", "cron": "not a cron"}, "INVALID_SCHEDULE"),
        ({"schedule_type": "interval"}, "INVALID_SCHEDULE"),
        ({"pause_min_seconds": 50, "pause_max_seconds": 10}, "PAUSE_RANGE_INVALID"),
        ({"activity_reaction_chance": 101}, "VALUE_OUT_OF_RANGE"),
        ({"comment_post_offset": 0}, "VALUE_OUT_OF_RANGE"),
        ({"ai_buffer": 11}, "VALUE_OUT_OF_RANGE"),
        ({"ai_mode": "approval"}, "AI_TEMPLATE_REQUIRED"),
        ({"sender_mode": "nope"}, "INVALID_VALUE"),
        ({"bogus": 1}, "UNKNOWN_FIELDS"),
        ({"starts_at": NOW, "ends_at": NOW - timedelta(days=1)}, "END_BEFORE_START"),
        ({"run_at": datetime(2026, 1, 1)}, "NAIVE_DATETIME"),
    ],
)
async def test_validation(db, w, kwargs, code):
    with pytest.raises(CampaignError) as exc:
        await campaigns.create_campaign(db, w.a.id, "x", **kwargs)
    assert exc.value.code == code


async def test_name_required(db, w):
    with pytest.raises(CampaignError) as exc:
        await campaigns.create_campaign(db, w.a.id, "   ")
    assert exc.value.code == "NAME_REQUIRED"


async def test_fixed_sender_must_belong_to_campaign(db, w):
    with pytest.raises(CampaignError) as exc:
        await campaigns.create_campaign(
            db, w.a.id, "x", account_ids=[w.a1.id], targets=[TargetInput(w.g1.id, account_id=w.a2.id)]
        )
    assert exc.value.code == "TARGET_ACCOUNT_NOT_IN_CAMPAIGN"
    c = await campaigns.create_campaign(
        db, w.a.id, "x", sender_mode="fixed", account_ids=[w.a1.id], targets=[TargetInput(w.g1.id, account_id=w.a1.id)]
    )
    assert c.targets[0].account_id == w.a1.id


async def test_ai_campaign(db, w):
    c = await campaigns.create_campaign(db, w.a.id, "ai", ai_template_id=w.tpl.id, ai_mode="auto", ai_buffer=4)
    assert (c.ai_template_id, c.ai_mode, c.ai_buffer) == (w.tpl.id, CampaignAiMode.AUTO, 4)
    assert campaigns.readiness_problems(c) == ["NO_ACCOUNTS", "NO_TARGETS"]  # AI replaces posts


# --- update -----------------------------------------------------------------------------------------------------------


async def test_update_replaces_lists_and_keeps_target_state(db, w):
    c = await full(db, w)
    await db.commit()
    target = next(t for t in c.targets if t.chat_id == w.g1.id)
    target.last_account_id = w.a2.id  # round-robin cursor must survive an edit
    await campaigns.update_campaign(
        db,
        c,
        name="Renamed",
        post_ids=[w.p1.id],
        account_ids=[w.a1.id],
        targets=[TargetInput(w.g1.id, comment_post_offset=3)],
    )
    await db.commit()
    assert c.name == "Renamed"
    assert [cp.post_id for cp in c.posts] == [w.p1.id]
    assert [ca.account_id for ca in c.accounts] == [w.a1.id]
    assert len(c.targets) == 1 and c.targets[0].last_account_id == w.a2.id and c.targets[0].comment_post_offset == 3


async def test_update_keeps_unmentioned_fields_and_clears_nullable(db, w):
    c = await full(db, w, pause_min_seconds=10, pause_max_seconds=20, pin=True)
    await campaigns.update_campaign(db, c, silent=True, pause_min_seconds=None, pause_max_seconds=None, pin=None)
    assert c.silent is True and c.pin is True  # None for a required field = not given
    assert c.pause_min_seconds is None and c.pause_max_seconds is None  # None for a nullable field clears it
    assert c.interval_seconds == 3600


async def test_removing_account_clears_its_fixed_targets(db, w):
    c = await campaigns.create_campaign(
        db,
        w.a.id,
        "x",
        sender_mode="fixed",
        account_ids=[w.a1.id, w.a2.id],
        targets=[TargetInput(w.g1.id, account_id=w.a2.id)],
    )
    await campaigns.update_campaign(db, c, account_ids=[w.a1.id])
    assert c.targets[0].account_id is None


async def test_update_schedule_of_active_campaign_moves_next_run(db, w):
    c = await full(db, w)
    await campaigns.start_campaign(db, c, NOW)
    await campaigns.update_campaign(db, c, interval_seconds=300)
    assert c.next_run_at is not None and c.next_run_at > datetime.now(UTC) - timedelta(minutes=1)


async def test_failed_update_changes_nothing_persisted(db, w):
    c = await full(db, w)
    await db.commit()
    with pytest.raises(CampaignError):
        await campaigns.update_campaign(db, c, name="Changed", post_ids=[w.pb.id])
    await db.refresh(c)
    assert c.name == "Spring"


# --- lifecycle --------------------------------------------------------------------------------------------------------


async def test_start_requires_everything(db, w):
    c = await campaigns.create_campaign(db, w.a.id, "empty")
    with pytest.raises(CampaignError) as exc:
        await campaigns.start_campaign(db, c, NOW)
    assert exc.value.code == "CAMPAIGN_NOT_READY"
    assert exc.value.params["problems"] == ["NO_POSTS", "NO_ACCOUNTS", "NO_TARGETS"]


async def test_start_interval_pause_resume_stop(db, w):
    c = await full(db, w)
    await campaigns.start_campaign(db, c, NOW)
    assert c.status == CampaignStatus.ACTIVE and c.next_run_at == NOW
    with pytest.raises(CampaignError) as exc:
        await campaigns.start_campaign(db, c, NOW)
    assert exc.value.code == "CAMPAIGN_ALREADY_ACTIVE" and exc.value.kind == "conflict"

    db.add(
        Publication(
            user_id=w.a.id, account_id=w.a1.id, chat_id=w.g1.id, post_id=w.p1.id, campaign_id=c.id,
            scheduled_at=NOW, status=PublicationStatus.PENDING,
        )
    )  # fmt: skip
    await db.flush()
    assert await campaigns.pause_campaign(db, c) == 1
    pub = await db.scalar(select(Publication))
    assert (pub.status, pub.error_code) == (PublicationStatus.SKIPPED, "CAMPAIGN_PAUSED")

    c.last_run_at = NOW
    await campaigns.start_campaign(db, c, NOW + timedelta(minutes=10))  # resume continues the schedule
    # an interval campaign is saved as continuous (ADR-040): it looks at its chats every tick
    assert c.status == CampaignStatus.ACTIVE and c.next_run_at == NOW + timedelta(minutes=10, seconds=30)
    await campaigns.stop_campaign(db, c)
    assert c.status == CampaignStatus.FINISHED and c.next_run_at is None


async def test_pause_and_stop_need_a_running_campaign(db, w):
    c = await full(db, w)
    for action in (campaigns.pause_campaign, campaigns.stop_campaign):
        with pytest.raises(CampaignError) as exc:
            await action(db, c)
        assert exc.value.code == "CAMPAIGN_NOT_ACTIVE"


async def test_once_campaign_start_now_and_restart(db, w):
    c = await campaigns.create_campaign(
        db, w.a.id, "once", post_ids=[w.p1.id], account_ids=[w.a1.id], targets=[TargetInput(w.g1.id)]
    )
    await campaigns.start_campaign(db, c, NOW)
    assert c.run_at == NOW and c.next_run_at == NOW  # no time given: starts at once
    c.status, c.next_run_at, c.last_run_at = CampaignStatus.FINISHED, None, NOW  # the run happened
    later = NOW + timedelta(days=1)
    await campaigns.start_campaign(db, c, later)  # a finished one-time campaign may be run again
    assert c.status == CampaignStatus.ACTIVE and c.run_at == later and c.next_run_at == later


async def test_once_in_the_past_is_refused(db, w):
    c = await campaigns.create_campaign(
        db, w.a.id, "past", post_ids=[w.p1.id], account_ids=[w.a1.id], targets=[TargetInput(w.g1.id)],
        run_at=NOW - timedelta(days=1),
    )  # fmt: skip
    with pytest.raises(CampaignError) as exc:
        await campaigns.start_campaign(db, c, NOW)
    assert exc.value.code == "RUN_AT_IN_PAST"


async def test_schedule_ended_has_nothing_to_run(db, w):
    c = await full(db, w, ends_at=NOW - timedelta(hours=1), starts_at=NOW - timedelta(days=1))
    with pytest.raises(CampaignError) as exc:
        await campaigns.start_campaign(db, c, NOW)
    assert exc.value.code == "CAMPAIGN_ENDED"  # the end has passed: it has to be moved to run again


async def test_delete_keeps_history(db, w):
    c = await full(db, w)
    db.add(
        Publication(
            user_id=w.a.id, account_id=w.a1.id, chat_id=w.g1.id, post_id=w.p1.id, campaign_id=c.id,
            scheduled_at=NOW, status=PublicationStatus.SENT,
        )
    )  # fmt: skip
    await campaigns.start_campaign(db, c, NOW)
    with pytest.raises(CampaignError) as exc:
        await campaigns.delete_campaign(db, c, w.a.id)
    assert exc.value.code == "CAMPAIGN_ACTIVE"
    await campaigns.stop_campaign(db, c)
    await campaigns.delete_campaign(db, c, w.a.id)
    await db.commit()
    assert await db.scalar(select(Campaign)) is None
    pub = await db.scalar(select(Publication))
    assert pub is not None and pub.campaign_id is None and pub.status == PublicationStatus.SENT
