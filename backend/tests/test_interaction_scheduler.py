import contextlib
import random
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import InteractionGroup, InteractionMember, InteractionMessage, InteractionPair, TgAccount, User
from app.models.enums import (
    AccountStatus,
    InteractionGroupStatus,
    InteractionIntensity,
    InteractionMemberStatus,
    InteractionPairStatus,
)
from app.services.interaction import scheduler, service
from app.services.interaction.service import StepResult

NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)


def group(**kw) -> InteractionGroup:
    values = {"name": "g", "intensity": InteractionIntensity.MEDIUM, "active_from_hour": 9, "active_to_hour": 23,
              "timezone": "UTC"} | kw  # fmt: skip
    return InteractionGroup(**values)


# ---- working hours ----


def test_working_hours_and_next_window() -> None:
    g = group()
    assert scheduler.in_working_hours(g, NOW)
    night = NOW.replace(hour=2)
    assert not scheduler.in_working_hours(g, night)
    assert scheduler.next_window_start(g, night) == NOW.replace(hour=9)
    late = NOW.replace(hour=23, minute=30)
    assert scheduler.next_window_start(g, late) == (NOW + timedelta(days=1)).replace(hour=9)

    overnight = group(active_from_hour=20, active_to_hour=4)
    assert scheduler.in_working_hours(overnight, NOW.replace(hour=1))
    assert not scheduler.in_working_hours(overnight, NOW)
    assert scheduler.in_working_hours(group(active_from_hour=0, active_to_hour=0), night)  # around the clock

    kyiv = group(timezone="Europe/Kyiv")  # UTC+2 in November
    assert scheduler.in_working_hours(kyiv, NOW.replace(hour=7, minute=30))  # 09:30 in Kyiv
    assert scheduler.next_window_start(kyiv, NOW.replace(hour=2)) == NOW.replace(hour=7)


def test_paces_are_ordered() -> None:
    low, medium, high = (scheduler.PACES[i] for i in InteractionIntensity)
    assert low.action_minutes[0] > medium.action_minutes[0] > high.action_minutes[0]
    assert low.reply_minutes[1] > medium.reply_minutes[1] > high.reply_minutes[1]


# ---- database ----


async def seed(db, accounts=3, **group_kw):
    user = User(email="u@x.io")
    db.add(user)
    await db.flush()
    accs = [TgAccount(user_id=user.id, tg_user_id=6000 + i, session_enc="x", status=AccountStatus.ACTIVE,
                      first_name=f"A{i}") for i in range(accounts)]  # fmt: skip
    db.add_all(accs)
    await db.flush()
    g = await service.create_group(db, user.id, "g", [a.id for a in accs])
    for key, value in group_kw.items():
        setattr(g, key, value)
    await db.commit()
    return g, accs


def member_of(g, account) -> InteractionMember:
    return next(m for m in g.members if m.account_id == account.id)


async def test_start_spreads_members_and_due_members_lease(db) -> None:
    g, accs = await seed(db, accounts=3)
    await scheduler.start_group(db, g, NOW, random.Random(1))
    starts = [m.next_action_at for m in g.members]
    assert g.status == InteractionGroupStatus.ACTIVE and len(set(starts)) == 3
    assert all(NOW <= t <= NOW + timedelta(seconds=90) for t in starts)  # 30 s per member ramp
    await db.commit()

    due = await scheduler.due_members(db, NOW + timedelta(minutes=5), limit=2)
    await db.commit()
    assert len(due) == 2
    leased = [m for m in g.members if m.id in due]
    assert all(m.next_action_at == NOW + timedelta(minutes=5) + scheduler.LEASE for m in leased)
    assert len(await scheduler.due_members(db, NOW + timedelta(minutes=5), limit=5)) == 1  # the third one only


async def test_due_members_out_of_hours_and_end(db) -> None:
    g, _ = await seed(db, accounts=2, status=InteractionGroupStatus.ACTIVE)
    night = NOW.replace(hour=2)
    assert await scheduler.due_members(db, night) == []
    assert all(NOW.replace(hour=9) <= m.next_action_at <= NOW.replace(hour=9, minute=30) for m in g.members)
    assert all((m.last_step, m.last_step_note) == ("idle", "OUT_OF_HOURS") for m in g.members)  # said on the page

    g.ends_at = NOW - timedelta(minutes=1)
    for m in g.members:
        m.next_action_at = None
    await db.commit()
    assert await scheduler.due_members(db, NOW) == []
    assert g.status == InteractionGroupStatus.STOPPED


async def add_pair(db, g, a, b, last_sender, minutes_ago=5, status=InteractionPairStatus.ACTIVE, now=NOW):
    """`now`: the clock the test plans with. `run_step` reads the real clock, so its tests pass `datetime.now(UTC)`:
    with the fixed NOW the dialog would be hours old by then and closed as stale."""
    first, second = sorted((a.id, b.id))
    pair = InteractionPair(group_id=g.id, account_a_id=first, account_b_id=second, status=status, topic="t",
                           last_sender_id=last_sender.id if last_sender else None, created_at=now - timedelta(hours=1),
                           last_message_at=now - timedelta(minutes=minutes_ago))  # fmt: skip
    db.add(pair)
    await db.flush()
    return pair


class Fixed(random.Random):
    def __init__(self, value):
        super().__init__(0)
        self.value = value

    def random(self):
        return self.value


async def test_plan_reply_first_then_react_on_limits(db, monkeypatch) -> None:
    g, (a, b, _) = await seed(db)
    await add_pair(db, g, a, b, last_sender=b)
    plan = await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.5))
    assert (plan.action, plan.partner_id) == ("reply", b.id)
    # with dialogs still to start today, it sometimes starts one first (the waiting partner gets the next step)
    assert (await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.01))).action == "start"
    monkeypatch.setattr(scheduler.get_settings(), "interaction_max_new_dialogs_per_day", 0)
    assert (await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.01))).action == "react"  # sometimes
    monkeypatch.setattr(scheduler.get_settings(), "interaction_max_new_dialogs_per_day", 5)
    # B already wrote and waits: B is not asked to reply to itself
    assert (await scheduler.plan_action(db, g, member_of(g, b), NOW, Fixed(0.99))).action == "browse"

    monkeypatch.setattr(scheduler.get_settings(), "interaction_max_messages_per_day", 1)
    db.add(InteractionMessage(group_id=g.id, pair_id=1, sender_account_id=a.id, receiver_account_id=b.id, text="x",
                              created_at=NOW - timedelta(hours=2)))  # fmt: skip
    await db.flush()
    plan = await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.5))
    assert plan.action == "react" and plan.reason == "LIMIT_DAY"  # over the daily limit: only reactions


async def test_plan_start_dialog_with_rotation(db) -> None:
    g, (a, b, c) = await seed(db)
    await add_pair(db, g, a, b, last_sender=None, status=InteractionPairStatus.CLOSED)  # talked with B before
    plan = await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.1))
    assert plan.action == "start"
    partner = await scheduler.choose_partner(db, g, a.id, {x.id: x for x in (a, b, c)}, [], random.Random(5))
    assert partner in (b.id, c.id)
    picks = {await scheduler.choose_partner(db, g, a.id, {x.id: x for x in (a, b, c)}, [], Fixed(0.0))
             for _ in range(3)}  # fmt: skip
    assert picks == {c.id}  # C (never talked to) goes first in the rotation
    assert (await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.9))).action == "browse"


async def test_plan_limits_and_single_account(db, monkeypatch) -> None:
    g, (a, b) = await seed(db, accounts=2)
    b.status = AccountStatus.PAUSED
    await db.flush()
    plan = await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.0))
    assert plan.action == "browse" and plan.reason == "SINGLE_ACCOUNT"  # pair actions need 2 available accounts

    b.status = AccountStatus.ACTIVE
    monkeypatch.setattr(scheduler.get_settings(), "interaction_max_active_dialogs", 1)
    other = await add_pair(db, g, a, b, last_sender=a)  # A waits for B: no new dialog for A
    assert (await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.0))).action == "browse"
    other.last_message_at = NOW - timedelta(hours=13)  # unanswered for too long: closed
    await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.9))
    assert other.status == InteractionPairStatus.CLOSED

    member_of(g, a).paused_until = NOW + timedelta(hours=1)
    assert (await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.0))).action == "idle"


class FakePool:
    def __init__(self):
        self.used: list[int] = []

    @contextlib.asynccontextmanager
    async def client(self, account, keep_alive=False):
        assert keep_alive  # interaction keeps the connection open between actions
        self.used.append(account.id)
        yield object()


async def test_run_step_reply_wakes_partner_and_browse(db, monkeypatch) -> None:
    g, (a, b, _) = await seed(db, status=InteractionGroupStatus.ACTIVE)
    await add_pair(db, g, a, b, last_sender=b, now=datetime.now(UTC))
    member_of(g, b).next_action_at = datetime.now(UTC) + timedelta(hours=3)
    await db.commit()

    async def fake_dialog(db_, group_id, sender, receiver, client, **kw):
        return StepResult("sent", text="hola")

    monkeypatch.setattr(service, "dialog_step", fake_dialog)
    pool = FakePool()
    outcome = await scheduler.run_step(db, member_of(g, a).id, pool, activity_runner=None, limiter=None,
                                       rng=Fixed(0.5))  # fmt: skip
    assert outcome == "reply: sent" and pool.used == [a.id]
    await db.refresh(member_of(g, b))
    assert member_of(g, b).next_action_at < datetime.now(UTC) + timedelta(minutes=11)  # partner answers soon
    assert member_of(g, a).next_action_at > datetime.now(UTC) + timedelta(minutes=9)

    class Runner:
        async def run(self, client, account, seconds, options):
            from app.services.telegram.activity import ActivityStats

            return ActivityStats(chats=2, views=5)

    outcome = await scheduler.run_step(db, member_of(g, b).id, pool, activity_runner=Runner(), limiter=None,
                                       rng=Fixed(0.99))  # fmt: skip
    assert outcome.startswith("browse: chats=2 views=5")


async def test_run_step_skips_inactive(db) -> None:
    g, (a, *_) = await seed(db)  # group is paused
    assert await scheduler.run_step(db, member_of(g, a).id, FakePool(), activity_runner=None, limiter=None) == "noop"
    g.status = InteractionGroupStatus.ACTIVE
    member_of(g, a).status = InteractionMemberStatus.LEFT
    await db.commit()
    assert await scheduler.run_step(db, member_of(g, a).id, FakePool(), activity_runner=None, limiter=None) == "noop"


async def test_run_step_keeps_wake_up_set_during_the_step(db, monkeypatch) -> None:
    g, (a, b, _) = await seed(db, status=InteractionGroupStatus.ACTIVE)
    await add_pair(db, g, a, b, last_sender=b, now=datetime.now(UTC))
    member_a = member_of(g, a)
    member_a.next_action_at = datetime.now(UTC) + scheduler.LEASE  # leased by the tick
    await db.commit()
    woken_at = datetime.now(UTC) + timedelta(minutes=1)

    async def fake_dialog(db_, group_id, sender, receiver, client, **kw):
        # meanwhile the partner's step wakes A up (another session)
        await db_.execute(
            InteractionMember.__table__.update()
            .where(InteractionMember.id == member_a.id)
            .values(next_action_at=woken_at)
        )
        return StepResult("sent", text="hola")

    monkeypatch.setattr(service, "dialog_step", fake_dialog)
    await scheduler.run_step(db, member_a.id, FakePool(), activity_runner=None, limiter=None, rng=Fixed(0.5))
    await db.refresh(member_a)
    assert member_a.next_action_at == woken_at  # not overwritten by the later own schedule


# ---- safety (stage 5) ----


class ForgetPool(FakePool):
    def __init__(self):
        super().__init__()
        self.forgotten: list[int] = []

    async def forget(self, account_id):
        self.forgotten.append(account_id)


def failing_dialog(exc):
    async def dialog(db_, group_id, sender, receiver, client, **kw):
        raise exc

    return dialog


async def run_with_error(db, monkeypatch, exc, setup=None):
    g, (a, b, _) = await seed(db, status=InteractionGroupStatus.ACTIVE)
    await add_pair(db, g, a, b, last_sender=b, now=datetime.now(UTC))
    if setup:
        setup(a)
    await db.commit()
    monkeypatch.setattr(service, "dialog_step", failing_dialog(exc))
    reported: list = []

    async def reporter(account_id, trigger):
        reported.append((account_id, trigger))

    pool = ForgetPool()
    outcome = await scheduler.run_step(db, member_of(g, a).id, pool, activity_runner=None, limiter=None,
                                       spam_reporter=reporter, rng=Fixed(0.5))  # fmt: skip
    return outcome, g, a, reported, pool


async def events_of(db, account, type_):
    from sqlalchemy import select

    from app.models import AccountEvent

    return list(await db.scalars(select(AccountEvent).where(AccountEvent.account_id == account.id,
                                                             AccountEvent.type == type_)))  # fmt: skip


async def test_flood_wait_pauses_member_only(db, monkeypatch) -> None:
    from telethon import errors as tg_errors

    from app.models.enums import AccountEventType

    outcome, g, a, reported, _ = await run_with_error(db, monkeypatch, tg_errors.FloodWaitError(None, capture=30))
    assert outcome == "flood_wait 30" and reported == []  # short: SpamBot is not bothered
    member = member_of(g, a)
    await db.refresh(member)
    await db.refresh(a)
    assert member.paused_until > datetime.now(UTC) + timedelta(seconds=80) and a.status == AccountStatus.ACTIVE
    assert member.next_action_at >= member.paused_until
    assert (await events_of(db, a, AccountEventType.FLOOD_WAIT))[0].data["during"] == "interaction"


async def test_long_flood_wait_asks_spambot(db, monkeypatch) -> None:
    from telethon import errors as tg_errors

    outcome, _, a, reported, _ = await run_with_error(db, monkeypatch, tg_errors.FloodWaitError(None, capture=3600))
    assert reported == [(a.id, "interaction_flood")]


async def test_peer_flood_pauses_account_and_asks_spambot(db, monkeypatch) -> None:
    from telethon import errors as tg_errors

    outcome, g, a, reported, _ = await run_with_error(db, monkeypatch, tg_errors.PeerFloodError(None))
    await db.refresh(a)
    assert outcome == "restricted PEER_FLOOD" and a.status == AccountStatus.PAUSED and a.last_error == "PEER_FLOOD"
    assert reported == [(a.id, "interaction")]
    assert member_of(g, a).status == InteractionMemberStatus.ACTIVE  # back automatically when the pause is over
    assert (await scheduler.plan_action(db, g, member_of(g, a), datetime.now(UTC))).action == "idle"


async def test_dead_session_takes_member_out(db, monkeypatch) -> None:
    from telethon import errors as tg_errors

    outcome, g, a, _, pool = await run_with_error(db, monkeypatch, tg_errors.AuthKeyUnregisteredError(None))
    member = member_of(g, a)
    await db.refresh(member)
    await db.refresh(a)
    assert a.status == AccountStatus.DEAD and member.status == InteractionMemberStatus.LEFT
    assert member.left_reason == "ACCOUNT_DEAD" and pool.forgotten == [a.id]


async def test_bare_bad_requests_lead_to_spam_check(db, monkeypatch) -> None:
    from telethon import errors as tg_errors

    def streak(a):
        a.bad_request_streak = 2

    outcome, _, a, reported, _ = await run_with_error(
        db, monkeypatch, tg_errors.BadRequestError(None, "SOMETHING_UNKNOWN"), setup=streak
    )
    await db.refresh(a)
    assert outcome == "spam_suspected" and a.last_error == "SPAM_SUSPECTED" and a.status == AccountStatus.PAUSED
    assert reported == [(a.id, "interaction")]


async def test_interaction_events_are_hourly(db, monkeypatch) -> None:
    from app.models.enums import AccountEventType

    g, (a, *_) = await seed(db)
    await scheduler.record_interaction(db, a.id, g.id, {"steps": 1, "messages": 1, "tokens": 900})
    await scheduler.record_interaction(db, a.id, g.id, {"steps": 1, "views": 4, "messages": 0})
    await db.commit()
    (event,) = await events_of(db, a, AccountEventType.INTERACTION)
    assert event.data == {"group": g.id, "steps": 2, "messages": 1, "tokens": 900, "views": 4}


async def test_browsing_off_means_talking_only(db, monkeypatch) -> None:
    """ADR-037: with browsing off a free step starts a dialog whenever one is allowed, otherwise the account rests."""
    g, (a, b, _) = await seed(db, browse_enabled=False)
    # 0.99 would mean "browse" with browsing on
    assert (await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.99))).action == "start"
    monkeypatch.setattr(scheduler.get_settings(), "interaction_max_new_dialogs_per_day", 0)
    plan = await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.99))
    assert (plan.action, plan.reason) == ("idle", "NEW_DIALOGS_DAY")  # the limit in the way, not just "browsing off"

    solo, (alone,) = await seed_more(db, 1, browse_enabled=False)
    assert (await scheduler.plan_action(db, solo, member_of(solo, alone), NOW, Fixed(0.5))).reason == "SINGLE_ACCOUNT"


def test_browse_reaction_chance_from_group_or_intensity() -> None:
    medium = scheduler.PACES[InteractionIntensity.MEDIUM].browse_reaction_chance
    assert scheduler.browse_reaction_chance(group()) == medium
    assert scheduler.browse_reaction_chance(group(browse_reaction_chance=0)) == 0  # likes off, browsing on


async def seed_more(db, accounts, **group_kw):
    user = await db.scalar(select(User))
    accs = [TgAccount(user_id=user.id, tg_user_id=7000 + i, session_enc="x", status=AccountStatus.ACTIVE)
            for i in range(accounts)]  # fmt: skip
    db.add_all(accs)
    await db.flush()
    g = await service.create_group(db, user.id, "solo", [x.id for x in accs])
    for key, value in group_kw.items():
        setattr(g, key, value)
    await db.commit()
    return g, accs


async def test_new_dialog_limit_counts_only_dialogs_the_account_started(db, monkeypatch) -> None:
    """Bug 2026-11-10: the limit counted every dialog the account took part in (also invited ones, in any group), so
    accounts that had talked in one group never started a dialog in a new one."""
    g, (a, b, c) = await seed(db)
    for partner, starter in ((b, b), (c, c), (b, None)):  # invited twice, one attempt that sent nothing
        pair = await add_pair(db, g, a, partner, last_sender=starter, status=InteractionPairStatus.CLOSED)
        pair.started_by = starter.id if starter else None
    await db.commit()
    assert await scheduler.dialogs_started_since(db, a.id, NOW - timedelta(days=1)) == 0
    monkeypatch.setattr(scheduler.get_settings(), "interaction_max_new_dialogs_per_day", 1)
    assert (await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.1))).action == "start"

    pair = await add_pair(db, g, a, c, last_sender=a, status=InteractionPairStatus.CLOSED)
    pair.started_by = a.id  # its own start (another group would count too)
    await db.commit()
    assert await scheduler.dialogs_started_since(db, a.id, NOW - timedelta(days=1)) == 1
    assert (await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.1))).action == "browse"  # limit reached


async def test_owner_limits_from_the_admin_area_apply_at_once(db) -> None:
    from app.services.settings import ACCOUNT_LIMITS, set_setting

    g, (a, _, _) = await seed(db)
    assert (await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.1))).action == "start"
    await set_setting(db, ACCOUNT_LIMITS, {"interaction_max_new_dialogs_per_day": 0}, None)
    assert (await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.1))).action == "browse"


# ---- why a member does not write: the group page shows how its last step ended ----


async def test_the_plan_names_what_stops_a_new_dialog(db, monkeypatch) -> None:
    g, (a, b, c) = await seed(db, browse_enabled=False)
    settings = scheduler.get_settings()
    monkeypatch.setattr(settings, "interaction_max_messages_per_hour", 1)
    done = await add_pair(db, g, c, b, last_sender=c, status=InteractionPairStatus.CLOSED)
    db.add(InteractionMessage(group_id=g.id, pair_id=done.id, sender_account_id=c.id, receiver_account_id=b.id,
                              text="x", created_at=NOW - timedelta(minutes=10)))  # fmt: skip
    await db.flush()
    assert (await scheduler.plan_action(db, g, member_of(g, c), NOW, Fixed(0.5))).reason == "LIMIT_HOUR"
    monkeypatch.setattr(settings, "interaction_max_active_dialogs", 1)
    await add_pair(db, g, a, b, last_sender=a)  # A waits for B: its one dialog is open
    assert (await scheduler.plan_action(db, g, member_of(g, a), NOW, Fixed(0.5))).reason == "ACTIVE_DIALOGS"
    monkeypatch.setattr(settings, "interaction_max_messages_per_hour", 8)
    plan = await scheduler.plan_action(db, g, member_of(g, c), NOW, Fixed(0.5))
    assert (plan.action, plan.reason) == ("idle", "NO_FREE_PARTNER")  # A and B have their one dialog each


class NoConnectionPool(FakePool):
    @contextlib.asynccontextmanager
    async def client(self, account, keep_alive=False):
        from app.services.telegram.pool import AccountUnreachable

        raise AccountUnreachable(ConnectionError("proxy down"))
        yield  # pragma: no cover


async def test_every_step_leaves_how_it_ended(db, monkeypatch) -> None:
    """The time came and nothing was written: the page tells why instead of only moving the time on."""
    g, (a, b, _) = await seed(db, status=InteractionGroupStatus.ACTIVE)
    await add_pair(db, g, a, b, last_sender=b, now=datetime.now(UTC))
    await db.commit()
    results = iter([StepResult("no_peer", code="PEER_NOT_FOUND"), StepResult("sent", text="hola")])

    async def dialog(db_, group_id, sender, receiver, client, **kw):
        return next(results)

    monkeypatch.setattr(service, "dialog_step", dialog)
    member = member_of(g, a)

    async def step(pool=None) -> tuple[str | None, str | None]:
        await scheduler.run_step(db, member.id, pool or FakePool(), activity_runner=None, limiter=None,
                                 rng=Fixed(0.5))  # fmt: skip
        await db.refresh(member)
        assert member.last_step_at is not None
        return member.last_step, member.last_step_note

    assert await step() == ("no_peer", "A1")  # could not find B in Telegram
    assert await step() == ("sent", "A1")
    assert await step(NoConnectionPool()) == ("no_connection", None)
    a.status = AccountStatus.PAUSED
    await db.commit()
    assert await step() == ("idle", "ACCOUNT_NOT_AVAILABLE")


async def test_a_telegram_refusal_is_the_last_step_too(db, monkeypatch) -> None:
    from telethon import errors as tg_errors

    _, g, a, _, _ = await run_with_error(db, monkeypatch, tg_errors.FloodWaitError(None, capture=30))
    member = member_of(g, a)
    await db.refresh(member)
    assert (member.last_step, member.last_step_note) == ("flood_wait", "30")
