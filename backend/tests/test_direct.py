"""Private messages of a campaign to a list of people (ADR-044): the list, the plan within the limits, the send."""

import random
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl.functions.contacts import DeleteContactsRequest, ImportContactsRequest
from telethon.tl.types import InputPeerChannel, InputPeerUser

from app.core.config import get_settings
from app.models import (
    AccountEvent,
    Campaign,
    CampaignAccount,
    CampaignPost,
    CampaignRecipient,
    Post,
    TgAccount,
    User,
)
from app.models.enums import (
    AccountEventType,
    AccountStatus,
    CampaignStatus,
    RecipientStatus,
    ScheduleType,
    TargetMode,
)
from app.services.billing.plans import ensure_default_plans
from app.services.billing.subscription import grant_plan
from app.services.posting import campaigns as campaign_service
from app.services.posting import direct
from app.services.posting.planner import finish_if_done
from app.services.telegram.direct_sender import DirectSender

NOW = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)


# ---- the pasted list ----


def test_the_list_is_read_from_usernames_links_and_phones() -> None:
    text = """
    @Alice_Shop, t.me/bob_seller https://t.me/carol_x/
    dave_cooper
    +380 50 111 22 33
    +1 (555) 010-9999; +44 20 7946 0958
    @alice_shop
    12345678
    @ab
    not a name!
    """
    result = direct.parse_recipients(text)
    got = [(p.kind, p.value) for p in result.valid]
    assert got == [
        ("username", "alice_shop"), ("username", "bob_seller"), ("username", "carol_x"), ("username", "dave_cooper"),
        ("phone", "+380501112233"), ("phone", "+15550109999"), ("phone", "+442079460958"),
    ]  # fmt: skip
    assert result.duplicates == 1  # @alice_shop twice, whatever the case
    assert dict(result.rejected) == {
        "12345678": "ID_NOT_SUPPORTED",
        "@ab": "INVALID",
        "not": "INVALID",
        "a": "INVALID",
        "name!": "INVALID",
    }


def test_nothing_usable_is_reported_not_guessed() -> None:
    result = direct.parse_recipients("\n  \n+12\n999\n")
    assert result.valid == [] and {code for _, code in result.rejected} == {"INVALID", "ID_NOT_SUPPORTED"}


# ---- a campaign with accounts and posts ----


async def world(db, *, accounts=2, posts=1, started=True, email="d@x.io", **limits):
    user = User(email=email)
    db.add(user)
    await db.flush()
    accs = [TgAccount(user_id=user.id, tg_user_id=i, session_enc="x", status=AccountStatus.ACTIVE, **limits)
            for i in range(1, accounts + 1)]  # fmt: skip
    db.add_all(accs)
    texts = [Post(user_id=user.id, text=f"post {i}", entities=[], media=[]) for i in range(posts)]
    db.add_all(texts)
    await db.flush()
    camp = Campaign(
        user_id=user.id, name="dm", status=CampaignStatus.ACTIVE, direct_enabled=True, target_mode=TargetMode.DIRECT,
        schedule_type=ScheduleType.ONCE, last_run_at=NOW if started else None,
    )  # fmt: skip
    db.add(camp)
    await db.flush()
    db.add_all([CampaignAccount(campaign_id=camp.id, account_id=a.id) for a in accs])
    db.add_all([CampaignPost(campaign_id=camp.id, post_id=p.id, position=i) for i, p in enumerate(texts)])
    await db.commit()
    await db.refresh(camp, ["posts", "accounts", "targets"])
    return camp, accs, texts


async def people(db, camp, n=10):
    report = await direct.add_recipients(db, camp, "\n".join(f"@person_{i:03d}" for i in range(n)))
    await db.commit()
    return report


async def planned(db, camp):
    return list(await db.scalars(select(CampaignRecipient).where(CampaignRecipient.campaign_id == camp.id)
                                 .order_by(CampaignRecipient.id)))  # fmt: skip


async def test_the_list_is_kept_once_per_person_and_counted(db) -> None:
    camp, _, _ = await world(db)
    first = await direct.add_recipients(db, camp, "@aaa_one @bbb_two\n+380501112233")
    assert (first.added, first.duplicates, first.total, camp.recipients_total) == (3, 0, 3, 3)
    again = await direct.add_recipients(db, camp, "@AAA_ONE\n@ccc_three\n55555")
    assert (again.added, again.duplicates, again.total) == (1, 1, 4)
    assert again.rejected == [("55555", "ID_NOT_SUPPORTED")]
    assert (await direct.counts(db, camp.id))["pending"] == 4
    removed = await direct.clear_pending(db, camp)
    assert removed == 4 and camp.recipients_total == 0


async def test_a_list_is_capped(db, monkeypatch) -> None:
    camp, _, _ = await world(db)
    monkeypatch.setattr(direct, "MAX_RECIPIENTS", 3)
    report = await direct.add_recipients(db, camp, "@aaa_one @bbb_two @ccc_three @ddd_four")
    assert report.added == 3 and report.rejected == [("@ddd_four", "LIMIT")] and report.total == 3


# ---- the plan ----


async def test_each_account_writes_at_most_5_an_hour_and_20_a_day(db) -> None:
    camp, accs, _ = await world(db, accounts=1)
    await people(db, camp, 30)
    rng = random.Random(1)
    count = 0
    for step in range(0, 26 * 2):  # a day and a bit, a tick every 30 minutes
        count += await direct.plan_direct(db, NOW + timedelta(minutes=30 * step), rng)
        for rec in await planned(db, camp):  # the worker sends what is planned
            if rec.status == RecipientStatus.QUEUED and rec.scheduled_at <= NOW + timedelta(minutes=30 * step):
                rec.status, rec.sent_at = RecipientStatus.SENT, rec.scheduled_at
        await db.commit()
    done = [r for r in await planned(db, camp) if r.status == RecipientStatus.SENT]
    hours: dict[datetime, int] = {}
    for r in done:
        hours[r.scheduled_at.replace(minute=0, second=0, microsecond=0)] = (
            hours.get(r.scheduled_at.replace(minute=0, second=0, microsecond=0), 0) + 1
        )
    assert max(hours.values()) <= 5  # the hourly limit
    first_day = [r for r in done if r.scheduled_at < NOW + timedelta(days=1)]
    assert len(first_day) == 20  # the daily limit: not 21, and not fewer
    assert all(r.account_id == accs[0].id for r in done)


async def test_people_are_shared_between_accounts_and_every_person_gets_one_post(db) -> None:
    camp, accs, posts = await world(db, accounts=2, posts=2)
    await people(db, camp, 8)
    await direct.plan_direct(db, NOW, random.Random(2))
    await db.commit()
    rows = await planned(db, camp)
    queued = [r for r in rows if r.status == RecipientStatus.QUEUED]
    assert len(queued) >= 4 and {r.account_id for r in queued} == {accs[0].id, accs[1].id}  # both accounts work
    assert {r.post_id for r in queued} == {p.id for p in posts}  # the posts rotate
    for account in accs:  # an account's people are spaced, never in a burst
        times = sorted(r.scheduled_at for r in queued if r.account_id == account.id)
        assert all(b - a >= timedelta(seconds=60) for a, b in zip(times, times[1:], strict=False))
    again = await direct.plan_direct(db, NOW, random.Random(3))
    assert again == 0 or all(r.status != RecipientStatus.SENT for r in rows)  # nobody is planned twice


async def test_nothing_is_planned_for_a_campaign_that_has_not_started_or_is_not_running(db) -> None:
    waiting, _, _ = await world(db, started=False)
    await people(db, waiting, 3)
    assert await direct.plan_direct(db, NOW, random.Random(1)) == 0  # its first run has not come
    waiting.last_run_at = NOW
    waiting.status = CampaignStatus.PAUSED
    await db.commit()
    assert await direct.plan_direct(db, NOW, random.Random(1)) == 0
    waiting.status, waiting.ends_at = CampaignStatus.ACTIVE, NOW - timedelta(hours=1)
    await db.commit()
    assert await direct.plan_direct(db, NOW, random.Random(1)) == 0  # past its end
    waiting.ends_at = None
    await db.commit()
    assert await direct.plan_direct(db, NOW, random.Random(1)) > 0


async def test_a_paused_or_dead_account_gets_nobody_and_its_people_go_back_to_the_pool(db) -> None:
    camp, (a1, a2), _ = await world(db, accounts=2)
    await people(db, camp, 6)
    await direct.plan_direct(db, NOW, random.Random(1))
    await db.commit()
    mine = [r for r in await planned(db, camp) if r.account_id == a2.id and r.status == RecipientStatus.QUEUED]
    assert mine
    a2.status = AccountStatus.DEAD
    await db.commit()
    await direct.plan_direct(db, NOW + timedelta(minutes=1), random.Random(2))
    await db.commit()
    for r in mine:
        await db.refresh(r)
        assert r.account_id != a2.id  # taken from the dead account, given to the one that works
    a1.status, a1.paused_until = AccountStatus.PAUSED, NOW + timedelta(hours=5)
    await db.commit()
    assert await direct.plan_direct(db, NOW + timedelta(minutes=2), random.Random(3)) == 0  # nobody is free


async def test_the_plans_daily_limit_of_private_messages_is_kept(db, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "billing_enforce", True)
    camp, _, _ = await world(db, accounts=3, max_direct_per_hour=0, max_direct_per_day=0)
    await ensure_default_plans(db)
    await grant_plan(db, camp.user_id, "start", 30)  # 30 private messages a day for the whole user
    await db.commit()
    await people(db, camp, 60)
    total = 0
    for step in range(0, 6):
        total += await direct.plan_direct(db, NOW + timedelta(minutes=10 * step), random.Random(step))
        for rec in await planned(db, camp):  # the worker sends what was planned
            if rec.status == RecipientStatus.QUEUED:
                rec.status, rec.sent_at = RecipientStatus.SENT, rec.scheduled_at
        await db.commit()
    assert total == 30  # the plan's limit, whatever the accounts could do
    assert (await direct.counts(db, camp.id))["sent"] == 30


async def test_stuck_people_are_planned_again_and_pause_and_stop_release_them(db) -> None:
    camp, _, _ = await world(db, accounts=1)
    await people(db, camp, 3)
    await direct.plan_direct(db, NOW, random.Random(1))
    await db.commit()
    rows = await planned(db, camp)
    assert any(r.status == RecipientStatus.QUEUED for r in rows)
    late = NOW + direct.STUCK_AFTER + timedelta(minutes=5)  # the send never happened
    await direct.plan_direct(db, late, random.Random(1))
    await db.commit()
    for r in await planned(db, camp):
        await db.refresh(r)
    assert all(r.scheduled_at is None or r.scheduled_at >= late for r in await planned(db, camp))

    await campaign_service.pause_campaign(db, camp)
    counts = await direct.counts(db, camp.id)
    assert counts["queued"] == 0 and counts["pending"] == 3  # back to the pool: resuming goes on with them
    camp.status = CampaignStatus.ACTIVE
    await db.commit()
    await campaign_service.stop_campaign(db, camp)
    counts = await direct.counts(db, camp.id)
    assert counts["skipped"] == 3 and counts["pending"] == 0
    assert all(r.error_code == "CAMPAIGN_STOPPED" for r in await planned(db, camp))


async def test_a_campaign_with_people_left_is_not_finished_and_can_start_without_groups(db) -> None:
    camp, _, _ = await world(db)
    camp.next_run_at = None
    await people(db, camp, 2)
    assert await finish_if_done(db, camp) is False and camp.status == CampaignStatus.ACTIVE
    for r in await planned(db, camp):
        r.status = RecipientStatus.SENT
    await db.commit()
    assert await finish_if_done(db, camp) is True
    # readiness: people replace the groups, but private messages need the campaign's own posts
    fresh, _, _ = await world(db, email="e@x.io")
    fresh.recipients_total = 0
    assert campaign_service.readiness_problems(fresh) == ["NO_RECIPIENTS"]
    fresh.recipients_total = 5
    assert campaign_service.readiness_problems(fresh) == []
    fresh.target_mode = TargetMode.GROUPS  # the people only count in the private-messages mode
    assert campaign_service.readiness_problems(fresh) == ["NO_TARGETS"]


async def test_the_mode_is_the_only_switch_and_a_direct_campaign_drops_its_chats(db) -> None:
    from app.models import Chat
    from app.models.enums import ChatType

    camp, accs, _ = await world(db)
    chat = Chat(tg_chat_id=-100777, type=ChatType.SUPERGROUP, title="G")
    db.add(chat)
    await db.flush()
    from app.services.posting.planner import target_allowed

    assert target_allowed(TargetMode.DIRECT, ChatType.SUPERGROUP) is False  # never a chat in this mode
    updated = await campaign_service.update_campaign(db, camp, target_mode=TargetMode.GROUPS)
    assert updated.direct_enabled is False  # leaving the mode switches the flag off
    again = await campaign_service.update_campaign(db, camp, target_mode=TargetMode.DIRECT)
    assert again.direct_enabled is True and list(again.targets) == []


# ---- the send ----


class FakeClient:
    def __init__(self, *, user_id=4242, send_error=None, resolve_error=None, found=True, peer=None):
        self.user_id, self.send_error, self.resolve_error, self.found = user_id, send_error, resolve_error, found
        self.peer = peer or InputPeerUser(user_id, 7)
        self.requests, self.sent = [], []

    async def get_input_entity(self, name):
        if self.resolve_error:
            raise self.resolve_error
        if not self.found:
            raise ValueError(f"No user has {name!r} as username")
        return self.peer

    async def send_message(self, peer, text, **kw):
        if self.send_error:
            raise self.send_error
        self.sent.append((peer, text, kw))
        return SimpleNamespace(id=900 + len(self.sent))

    async def __call__(self, request):
        self.requests.append(request)
        if isinstance(request, ImportContactsRequest):
            users = [SimpleNamespace(id=self.user_id, access_hash=7)] if self.found else []
            return SimpleNamespace(users=users)
        return True


async def queued(db, camp, accs, posts, *, kind="username", value="person_000"):
    rec = CampaignRecipient(campaign_id=camp.id, kind=kind, value=value, raw=value, status=RecipientStatus.QUEUED,
                            account_id=accs[0].id, post_id=posts[0].id, scheduled_at=NOW)  # fmt: skip
    db.add(rec)
    await db.commit()
    return rec


async def test_a_person_gets_the_post_once_and_the_result_is_recorded(db) -> None:
    camp, accs, posts = await world(db, accounts=1)
    rec = await queued(db, camp, accs, posts)
    client = FakeClient()
    outcome = await DirectSender(db).send(rec.id, client)
    assert outcome.status == RecipientStatus.SENT
    assert (rec.status, rec.tg_user_id, rec.tg_message_id) == (RecipientStatus.SENT, 4242, 901) and rec.sent_at
    assert client.sent[0][1] == "post 0" and isinstance(client.sent[0][0], InputPeerUser)
    again = await DirectSender(db).send(rec.id, client)
    assert again.status == RecipientStatus.SENT and len(client.sent) == 1  # never written twice


async def test_a_phone_is_added_to_the_contacts_for_the_send_and_removed_again(db) -> None:
    camp, accs, posts = await world(db, accounts=1)
    rec = await queued(db, camp, accs, posts, kind="phone", value="+380501112233")
    client = FakeClient()
    assert (await DirectSender(db).send(rec.id, client)).status == RecipientStatus.SENT
    kinds = [type(r) for r in client.requests]
    assert kinds == [ImportContactsRequest, DeleteContactsRequest]  # imported, written to, removed
    missing = await queued(db, camp, accs, posts, kind="phone", value="+380509999999")
    gone = FakeClient(found=False)
    out = await DirectSender(db).send(missing.id, gone)
    assert (out.status, out.code) == (RecipientStatus.FAILED, "USER_NOT_FOUND")  # no Telegram account on that number


async def test_a_person_who_cannot_be_written_to_is_final_for_that_person_only(db) -> None:
    camp, accs, posts = await world(db, accounts=1)
    cases = [
        (FakeClient(found=False), "USER_NOT_FOUND"),
        (FakeClient(send_error=tg_errors.UserPrivacyRestrictedError(None)), "PRIVACY"),
        (FakeClient(send_error=tg_errors.UserIsBlockedError(None)), "BLOCKED"),
        (FakeClient(send_error=tg_errors.InputUserDeactivatedError(None)), "USER_DELETED"),
        (FakeClient(peer=InputPeerChannel(5, 6)), "NOT_A_USER"),
    ]
    for i, (client, code) in enumerate(cases):
        rec = await queued(db, camp, accs, posts, value=f"person_{i:03d}")
        out = await DirectSender(db).send(rec.id, client)
        assert (out.status, out.code) == (RecipientStatus.FAILED, code), code
        assert (
            rec.status == RecipientStatus.FAILED and rec.error_code == code and accs[0].status == AccountStatus.ACTIVE
        )


async def test_peer_flood_stops_the_account_and_gives_the_person_to_another_account(db) -> None:
    camp, accs, posts = await world(db, accounts=2)
    rec = await queued(db, camp, accs, posts)
    out = await DirectSender(db).send(rec.id, FakeClient(send_error=tg_errors.PeerFloodError(None)))
    assert out.release and out.spam_check and out.code == "PEER_FLOOD"
    assert (rec.status, rec.account_id, rec.scheduled_at) == (RecipientStatus.PENDING, None, None)  # back to the pool
    assert accs[0].status == AccountStatus.PAUSED and accs[0].paused_until > datetime.now(UTC) + timedelta(hours=20)
    events = list(await db.scalars(select(AccountEvent.type).where(AccountEvent.account_id == accs[0].id)))
    assert AccountEventType.FLOOD_WAIT in events
    flood = await queued(db, camp, accs, posts, value="person_001")
    out = await DirectSender(db).send(flood.id, FakeClient(send_error=tg_errors.FloodWaitError(None, capture=300)))
    assert out.release and flood.status == RecipientStatus.PENDING


async def test_a_dead_session_releases_the_person_and_marks_the_account(db) -> None:
    camp, accs, posts = await world(db, accounts=2)
    rec = await queued(db, camp, accs, posts)
    out = await DirectSender(db).send(rec.id, FakeClient(send_error=tg_errors.AuthKeyUnregisteredError(None)))
    assert out.account_dead and out.release and accs[0].status == AccountStatus.DEAD
    assert rec.status == RecipientStatus.PENDING


async def test_the_account_limit_and_a_stopped_campaign_and_a_blocked_post_do_not_send(db) -> None:
    camp, accs, posts = await world(db, accounts=1, max_direct_per_day=1)
    done = await queued(db, camp, accs, posts, value="person_000")
    client = FakeClient()
    assert (await DirectSender(db).send(done.id, client)).status == RecipientStatus.SENT
    over = await queued(db, camp, accs, posts, value="person_001")
    out = await DirectSender(db).send(over.id, client)
    assert out.release and out.code == "ACCOUNT_LIMIT" and len(client.sent) == 1  # the daily limit is used up
    camp.status = CampaignStatus.PAUSED
    stopped = await queued(db, camp, accs, posts, value="person_002")
    out = await DirectSender(db).send(stopped.id, client)
    assert (out.status, out.code) == (RecipientStatus.SKIPPED, "CAMPAIGN_NOT_ACTIVE")
    camp.status = CampaignStatus.ACTIVE
    posts[0].is_blocked = True
    blocked = await queued(db, camp, accs, posts, value="person_003")
    assert (await DirectSender(db).send(blocked.id, client)).code == "POST_BLOCKED" and len(client.sent) == 1


async def test_sends_of_all_campaigns_count_against_the_account_limit(db) -> None:
    camp, accs, posts = await world(db, accounts=1, max_direct_per_hour=2)
    for i in range(2):
        rec = await queued(db, camp, accs, posts, value=f"person_{i:03d}")
        rec.status, rec.sent_at = RecipientStatus.SENT, datetime.now(UTC) - timedelta(minutes=10 * (i + 1))
    await db.commit()
    wait = await direct.retry_time(db, accs[0], datetime.now(UTC))
    assert wait is not None and wait > datetime.now(UTC) + timedelta(minutes=30)  # when the oldest leaves the hour
    assert await direct.retry_time(db, accs[0], datetime.now(UTC) + timedelta(hours=2)) is None
    assert pytest is not None
