"""A frozen account (ADR-065): told at once by any refused request, its dates and appeal link from Telegram's app
config, an incident for the analytics, the line before a block and the health rating; unfrozen only by Telegram."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from telethon import TelegramClient
from telethon import errors as tg_errors
from telethon.sessions import StringSession
from telethon.tl import types as tl
from telethon.tl.functions.messages import SendMessageRequest

from app.models import AccountEvent, Problem, TgAccount, User
from app.models.enums import AccountEventType, AccountStatus, ProblemType, SpamStatus
from app.services.analytics import limits
from app.services.analytics.problems import reconcile
from app.services.health import snapshots
from app.services.health.model import rating_of
from app.services.owner_tasks.service import skip_reason
from app.services.telegram import accounts as account_service
from app.services.telegram import freeze, spam
from app.services.telegram.client import ServiceClient
from app.services.telegram.errors import ErrorCategory, classify, is_unexplained_bad_request
from app.services.telegram.spam import SpamCheck, apply_spam_check
from app.workers import tg_worker

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
SINCE = NOW - timedelta(hours=5)
UNTIL = NOW + timedelta(days=30)


def config(since: int, until: int, url: str) -> SimpleNamespace:
    """What help.getAppConfig answers: Telegram's JSON as TL objects."""
    pairs = [
        ("freeze_since_date", tl.JsonNumber(since)),
        ("freeze_until_date", tl.JsonNumber(until)),
        ("freeze_appeal_url", tl.JsonString(url)),
        ("other", tl.JsonArray([tl.JsonBool(True), tl.JsonNull()])),
    ]
    return SimpleNamespace(hash=1, config=tl.JsonObject([tl.JsonObjectValue(k, v) for k, v in pairs]))


class ConfigClient:
    def __init__(self, answer: Any) -> None:
        self.answer = answer

    async def __call__(self, request: Any) -> Any:
        return self.answer


async def test_the_app_config_tells_when_it_was_frozen_when_it_is_deleted_and_where_to_appeal() -> None:
    info = await freeze.read(ConfigClient(config(int(SINCE.timestamp()), int(UNTIL.timestamp()), "https://t.me/sb")))  # type: ignore[arg-type]
    assert info == freeze.FreezeInfo(SINCE, UNTIL, "https://t.me/sb") and info.frozen
    free = await freeze.read(ConfigClient(config(0, 0, "")))  # type: ignore[arg-type]
    assert not free.frozen and free.until is None and free.appeal_url is None
    empty = await freeze.read(ConfigClient(SimpleNamespace(hash=1)))  # type: ignore[arg-type]
    assert not empty.frozen


def test_freeze_errors_are_the_accounts_trouble_not_the_chats_nor_a_spam_suspicion() -> None:
    for exc in (
        tg_errors.FrozenMethodInvalidError(request=None),
        tg_errors.FrozenParticipantMissingError(request=None),
    ):
        info = classify(exc)
        assert (info.code, info.category) == ("ACCOUNT_FROZEN", ErrorCategory.ACCOUNT_FROZEN)
        assert freeze.is_freeze_error(exc) and not is_unexplained_bad_request(exc)
    assert not freeze.is_freeze_error(tg_errors.FloodWaitError(request=None, capture=10))


async def test_the_client_tells_a_freeze_of_any_request_and_the_caller_still_gets_the_error(monkeypatch) -> None:
    async def refused(self, sender, request, ordered=False, flood_sleep_threshold=None):
        raise tg_errors.FrozenMethodInvalidError(request=request)

    monkeypatch.setattr(TelegramClient, "_call", refused)
    told: list[tuple[str, str]] = []
    client = ServiceClient(StringSession(), 1, "0" * 32)
    client.on_frozen = lambda exc, request: told.append((type(exc).__name__, request))
    with pytest.raises(tg_errors.FrozenMethodInvalidError):
        await client._call(None, SendMessageRequest(peer=tl.InputPeerSelf(), message="hi"))
    assert told == [("FrozenMethodInvalidError", "SendMessageRequest")]

    async def other(self, sender, request, ordered=False, flood_sleep_threshold=None):
        raise tg_errors.FloodWaitError(request=request, capture=5)

    monkeypatch.setattr(TelegramClient, "_call", other)
    with pytest.raises(tg_errors.FloodWaitError):
        await client._call(None, SendMessageRequest(peer=tl.InputPeerSelf(), message="hi"))
    assert len(told) == 1  # only a freeze is told


class FakeDB:
    def __init__(self) -> None:
        self.added: list[Any] = []

    def add(self, obj: Any) -> None:
        self.added.append(obj)


def test_marking_is_one_incident_and_a_later_error_keeps_the_pause() -> None:
    db, account = FakeDB(), TgAccount(id=1, status=AccountStatus.ACTIVE)
    assert freeze.mark(db, account, during="SendMessageRequest", code="FrozenMethodInvalidError", now=NOW)  # type: ignore[arg-type]
    assert (account.status, account.last_error) == (AccountStatus.PAUSED, freeze.FROZEN)
    assert account.paused_until > NOW + timedelta(days=365)  # no date known: no end (only an unfreeze lifts it)
    [event] = db.added
    assert event.type == AccountEventType.FROZEN and event.data["during"] == "send"
    account.paused_until = UNTIL
    assert not freeze.mark(db, account, during="JoinChannelRequest", now=NOW + timedelta(minutes=1))  # type: ignore[arg-type]
    assert len(db.added) == 1 and account.paused_until == UNTIL
    dead = TgAccount(id=2, status=AccountStatus.DEAD)
    assert not freeze.mark(db, dead, now=NOW) and dead.last_error is None  # type: ignore[arg-type]


def test_spambot_does_not_turn_a_frozen_account_into_blocked_nor_free_it() -> None:
    db, account = FakeDB(), TgAccount(id=1, status=AccountStatus.ACTIVE)
    freeze.mark(db, account, now=NOW)  # type: ignore[arg-type]
    until = account.paused_until
    for status in (SpamStatus.BLOCKED, SpamStatus.FREE, SpamStatus.LIMITED):
        apply_spam_check(db, account, SpamCheck(status, None, "x"), "manual", NOW)  # type: ignore[arg-type]
        assert (account.status, account.last_error, account.paused_until) == (
            AccountStatus.PAUSED,
            freeze.FROZEN,
            until,
        )
    assert account.spam_status == SpamStatus.LIMITED  # the answer itself is kept


def test_an_owner_task_skips_a_frozen_account() -> None:
    account = TgAccount(id=1, status=AccountStatus.PAUSED, last_error=freeze.FROZEN, paused_until=UNTIL)
    assert skip_reason(account, NOW) == "ACCOUNT_FROZEN"


async def test_resume_is_refused_for_a_frozen_account() -> None:
    account = TgAccount(id=1, status=AccountStatus.PAUSED, last_error=freeze.FROZEN, paused_until=UNTIL)
    with pytest.raises(account_service.AccountError):
        await account_service.resume_account(FakeDB(), account, 1)  # type: ignore[arg-type]


def test_the_incident_is_at_the_moment_telegram_froze_it() -> None:
    noticed = NOW
    event = AccountEvent(id=1, account_id=1, type=AccountEventType.FROZEN, created_at=noticed,
                         data={"during": "check", "since": SINCE.isoformat()})  # fmt: skip
    [incident] = limits.incidents_from_events([event])
    assert (incident.kind, incident.at, incident.during) == ("frozen", SINCE, "check")
    later = AccountEvent(id=2, account_id=1, type=AccountEventType.FROZEN, created_at=noticed, data={"since": None})
    assert limits.incidents_from_events([later])[0].at == noticed  # no date from Telegram yet: when it was noticed


def test_the_line_can_be_looked_for_before_a_freeze_only() -> None:
    t0 = datetime(2026, 3, 1, tzinfo=UTC)
    accounts, timelines, incidents = [], {}, {}
    for i in range(40):
        acc = TgAccount(id=i + 1, user_id=1, tg_user_id=i + 1, session_enc="x", created_at=t0 - timedelta(days=100))
        line = limits.Timeline()
        busy = i >= 20
        for day in range(10 if busy else 20):
            for k in range(60 if busy else 5):
                line.add("message", t0 + timedelta(days=day, hours=10, seconds=55 * k))
        line.sort()
        accounts.append(acc)
        timelines[acc.id] = line
        # half of the busy accounts were frozen, the other half limited by @SpamBot
        kind = "frozen" if i >= 30 else "spam_limited"
        incidents[acc.id] = [limits.Incident(t0 + timedelta(days=9, hours=20), kind)] if busy else []
    lines = limits.risk_lines(accounts, timelines, incidents, t0, t0 + timedelta(days=21))
    pick = {(x.kind, x.window, x.age, x.incident): x for x in lines}
    every, frozen = pick[("all", "24h", "all", "all")], pick[("all", "24h", "all", "frozen")]
    assert (every.status, every.line, every.incidents) == ("found", 5, 20)
    assert (frozen.status, frozen.line, frozen.incidents) == ("found", 5, 10)  # only the freezes


def test_a_frozen_account_is_rated_at_once_with_the_deletion_date_and_the_appeal_link() -> None:
    account = TgAccount(id=1, status=AccountStatus.PAUSED, last_error=freeze.FROZEN, health_rating=88,
                        health_reasons=[], health_advice=[{"code": "ok"}], frozen_until=UNTIL,
                        freeze_appeal_url="https://t.me/sb")  # fmt: skip
    rating, reasons, advice = snapshots.effective(account, NOW)
    assert rating == rating_of(snapshots.FROZEN_RISK) <= 5 and reasons[0]["factor"] == "frozen_now"
    assert advice == [{"code": "frozen", "until": UNTIL.isoformat(), "appeal_url": "https://t.me/sb"}]


# ---- with the database ----


async def _account(db, **kw) -> tuple[User, TgAccount]:
    user = User(email="f@x.io")
    db.add(user)
    await db.flush()
    acc = TgAccount(user_id=user.id, tg_user_id=1, session_enc="x", created_at=NOW - timedelta(days=40), **kw)
    db.add(acc)
    await db.commit()
    return user, acc


class FakeRedis:
    def __init__(self) -> None:
        self.jobs: list[tuple] = []

    async def enqueue_job(self, name: str, *args: Any, **kwargs: Any) -> None:
        self.jobs.append((name, *args))


async def test_two_reports_at_once_are_one_incident_and_one_check(db, monkeypatch) -> None:
    _, acc = await _account(db)

    class Factory:  # the worker opens its own sessions: the test's database
        def __call__(self):
            return async_sessionmaker(db.bind, expire_on_commit=False)()

    monkeypatch.setattr(tg_worker, "SessionFactory", Factory())
    redis = FakeRedis()
    results = await asyncio.gather(
        tg_worker.mark_frozen(acc.id, "FrozenMethodInvalidError", "SendMessageRequest", redis),
        tg_worker.mark_frozen(acc.id, "ACCOUNT_FROZEN", "publish", redis),
    )
    assert sorted(results) == [False, True]
    db.expunge_all()
    acc = await db.get(TgAccount, acc.id)
    assert (acc.status, acc.last_error) == (AccountStatus.PAUSED, freeze.FROZEN)
    events = list(await db.scalars(select(AccountEvent).where(AccountEvent.type == AccountEventType.FROZEN)))
    assert len(events) == 1
    assert [j[0] for j in redis.jobs] == ["freeze_check"]


async def test_the_check_keeps_the_dates_moves_the_incident_and_an_unfreeze_frees_the_account(db) -> None:
    _, acc = await _account(db)
    freeze.mark(db, acc, during="SendMessageRequest", code="FrozenMethodInvalidError", now=NOW)
    await db.commit()
    info = freeze.FreezeInfo(SINCE, UNTIL, "https://t.me/sb")
    assert await freeze.apply(db, acc, info, NOW) == "frozen"  # already marked: not a new incident
    await db.commit()
    assert (acc.frozen_since, acc.frozen_until, acc.freeze_appeal_url, acc.paused_until) == (
        SINCE, UNTIL, "https://t.me/sb", UNTIL)  # fmt: skip
    [event] = list(await db.scalars(select(AccountEvent).where(AccountEvent.type == AccountEventType.FROZEN)))
    assert event.data["since"] == SINCE.isoformat() and event.data["during"] == "send"

    await reconcile(db, NOW)
    await db.commit()
    [problem] = list(await db.scalars(select(Problem).where(Problem.type == ProblemType.ACCOUNT_FROZEN)))
    assert problem.details == {"until": UNTIL.isoformat(), "appeal_url": "https://t.me/sb"}

    assert await freeze.apply(db, acc, freeze.FreezeInfo(None, None, None), NOW + timedelta(days=2)) == "unfrozen"
    await db.commit()
    assert (acc.status, acc.last_error, acc.paused_until, acc.frozen_until) == (AccountStatus.ACTIVE, None, None, None)
    await reconcile(db, NOW + timedelta(days=2))
    await db.commit()
    assert (await db.get(Problem, problem.id)).resolved_at is not None
    assert await freeze.apply(db, acc, freeze.FreezeInfo(None, None, None), NOW) == "ok"


async def test_a_freeze_found_by_a_check_is_new(db) -> None:
    _, acc = await _account(db)
    assert await freeze.apply(db, acc, freeze.FreezeInfo(SINCE, UNTIL, None), NOW) == "new"
    await db.commit()
    assert acc.last_error == freeze.FROZEN and acc.paused_until == UNTIL
    incidents = await snapshots._incident_times(db, [acc.id], NOW - timedelta(days=1), NOW + timedelta(days=1))
    assert [(i.kind, i.at) for i in incidents[acc.id]] == [("frozen", SINCE)]  # a serious incident for the rating
    assert spam.FROZEN == freeze.FROZEN
