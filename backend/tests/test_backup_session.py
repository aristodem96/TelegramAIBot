"""The backup session of an account (ADR-043): making it, checking it, taking over when the main session dies."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl.functions.account import (
    ChangeAuthorizationSettingsRequest,
    GetAuthorizationsRequest,
    ResetAuthorizationRequest,
)
from telethon.tl.functions.auth import AcceptLoginTokenRequest

from app.api.queue import Queue, get_queue
from app.core import crypto
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import AccountEvent, TgAccount, User
from app.models.enums import AccountEventType, AccountStatus
from app.services.telegram import backup_session as bs

NOW = datetime(2026, 11, 14, 12, 0, tzinfo=UTC)
TG_ID = 777


class FakeMain:
    """The main session: accepts the QR token, can confirm / end authorizations."""

    def __init__(self, *, fresh=False, accept_error=None, age=timedelta(days=30)):
        self.requests, self.fresh, self.accept_error, self.age = [], fresh, accept_error, age

    async def __call__(self, request):
        self.requests.append(request)
        if isinstance(request, GetAuthorizationsRequest):
            other = SimpleNamespace(current=False, date_created=datetime.now(UTC) - timedelta(days=400))
            mine = SimpleNamespace(current=True, date_created=datetime.now(UTC) - self.age)
            return SimpleNamespace(authorizations=[other, mine])
        if isinstance(request, AcceptLoginTokenRequest):
            if self.accept_error:
                raise self.accept_error
            return SimpleNamespace(hash=555)
        if isinstance(request, ChangeAuthorizationSettingsRequest) and self.fresh:
            raise tg_errors.FreshResetAuthorisationForbiddenError(None)
        return True

    def asked(self, kind):
        return [r for r in self.requests if isinstance(r, kind)]


class FakeNew:
    """The new (backup) client or a client made with the stored backup string."""

    def __init__(self, *, user_id=TG_ID, wait_error=None, me_error=None, session="NEW-SESSION", me_id=None):
        self.user_id, self.wait_error, self.me_error, self.me_id = user_id, wait_error, me_error, me_id
        self.session = SimpleNamespace(save=lambda: session)
        self.connected = self.disconnected = False

    async def connect(self):
        self.connected = True

    async def disconnect(self):
        self.disconnected = True

    async def qr_login(self):
        async def wait(timeout=None):  # noqa: ASYNC109 - the fake of Telethon's QRLogin.wait
            if self.wait_error:
                raise self.wait_error
            return SimpleNamespace(id=self.user_id)

        return SimpleNamespace(token=b"token", wait=wait)

    async def get_me(self):
        if self.me_error:
            raise self.me_error
        return SimpleNamespace(id=self.me_id or TG_ID)


@pytest.fixture
def new_client(monkeypatch):
    """`backup_session._client` hands out this fake; tests replace its settings."""
    holder = SimpleNamespace(client=FakeNew())
    monkeypatch.setattr(bs, "_client", lambda account, session: holder.client)
    monkeypatch.setattr(bs, "_our_client", lambda account, session: holder.client)  # ADR-055: new backups are ours
    return holder


async def account(db, **kw):
    user = User(email=f"b{kw.pop('n', 1)}@x.io")
    db.add(user)
    await db.flush()
    values = dict(user_id=user.id, tg_user_id=TG_ID, session_enc=crypto.encrypt("MAIN"), status=AccountStatus.ACTIVE)
    acc = TgAccount(**(values | kw))
    db.add(acc)
    await db.commit()
    return acc


async def events(db, account_id):
    rows = await db.scalars(select(AccountEvent.type).where(AccountEvent.account_id == account_id))
    return [e.value if hasattr(e, "value") else e for e in rows]


# ---- making it ----


async def test_a_backup_is_made_from_the_main_session_and_stored_encrypted(db, new_client) -> None:
    acc, main = await account(db), FakeMain()
    confirmed = await bs.create_backup(db, main, acc)
    assert confirmed is True and bs.has_backup(acc)
    assert crypto.decrypt(acc.backup_session_enc) == "NEW-SESSION" and acc.backup_session_enc != "NEW-SESSION"
    assert (acc.backup_auth_hash, acc.backup_confirmed, acc.backup_error) == (555, True, None)
    assert (
        acc.session_enc != acc.backup_session_enc and crypto.decrypt(acc.session_enc) == "MAIN"
    )  # the main one is untouched
    assert main.asked(AcceptLoginTokenRequest)[0].token == b"token"  # the main session is the "phone" of the QR login
    assert new_client.client.disconnected and AccountEventType.BACKUP_CREATED.value in await events(db, acc.id)


async def test_a_young_main_session_gets_no_backup_yet_because_it_could_not_be_confirmed(db, new_client) -> None:
    acc = await account(db)
    main = FakeMain(age=timedelta(hours=5))
    with pytest.raises(bs.BackupError) as err:
        await bs.create_backup(db, main, acc)
    assert err.value.code == "MAIN_TOO_YOUNG" and not bs.has_backup(acc)
    assert 18 * 3600 < err.value.retry_after < 20 * 3600  # when the main session turns a day old
    assert main.asked(AcceptLoginTokenRequest) == []  # nothing was made: an unconfirmed backup would be ended
    edge = FakeMain(age=timedelta(hours=24, minutes=10))
    assert await bs.create_backup(db, edge, acc) is True  # just old enough


async def test_a_replaced_backup_is_ended_and_a_refused_confirmation_is_reported(db, new_client) -> None:
    acc = await account(db, backup_session_enc=crypto.encrypt("OLD"), backup_auth_hash=111)
    main = FakeMain(fresh=True)  # Telegram refuses the confirmation (age unknown to us)
    assert await bs.create_backup(db, main, acc) is False
    assert acc.backup_confirmed is False and acc.backup_auth_hash == 555
    ended = [r.hash for r in main.asked(ResetAuthorizationRequest)]
    assert ended == [111]  # the previous backup was ended in Telegram, the new one was not


async def test_a_session_of_another_account_or_a_timeout_stores_nothing(db, new_client) -> None:
    acc = await account(db)
    new_client.client = FakeNew(user_id=999)
    with pytest.raises(bs.BackupError) as err:
        await bs.create_backup(db, FakeMain(), acc)
    assert err.value.code == "WRONG_ACCOUNT" and not bs.has_backup(acc)
    new_client.client = FakeNew(wait_error=TimeoutError())
    with pytest.raises(bs.BackupError) as err:
        await bs.create_backup(db, FakeMain(), acc)
    assert err.value.code == "QR_TIMEOUT" and not bs.has_backup(acc)
    with pytest.raises(bs.BackupError) as err:
        await bs.create_backup(db, FakeMain(accept_error=tg_errors.AuthTokenExpiredError(None)), acc)
    assert err.value.code == "TOKEN_REJECTED"
    assert new_client.client.disconnected  # the new client is always let go


# ---- taking over ----


async def test_failover_makes_the_backup_the_main_session(db, new_client) -> None:
    acc = await account(db, status=AccountStatus.DEAD, last_error="AuthKeyDuplicatedError", backup_auth_hash=555,
                        backup_session_enc=crypto.encrypt("BACKUP"), backup_confirmed=True)  # fmt: skip
    new_client.client = FakeNew(session="BACKUP-REFRESHED")
    assert await bs.failover(db, acc) is True
    assert crypto.decrypt(acc.session_enc) == "BACKUP-REFRESHED"  # the data center info may have changed: kept
    assert (acc.status, acc.last_error, acc.paused_until) == (AccountStatus.ACTIVE, None, None)
    assert not bs.has_backup(acc) and acc.backup_auth_hash is None  # used up: a new one is made afterwards
    kinds = await events(db, acc.id)
    assert AccountEventType.SESSION_FAILOVER.value in kinds and AccountEventType.STATUS_CHANGED.value in kinds


async def test_failover_with_a_dead_backup_leaves_the_account_dead_and_records_the_loss(db, new_client) -> None:
    acc = await account(db, status=AccountStatus.DEAD, last_error="SessionRevokedError",
                        backup_session_enc=crypto.encrypt("BACKUP"), backup_created_at=NOW)  # fmt: skip
    new_client.client = FakeNew(me_error=tg_errors.UserDeactivatedBanError(None))  # the account itself is banned
    assert await bs.failover(db, acc) is False
    assert acc.status == AccountStatus.DEAD and not bs.has_backup(acc)
    assert acc.backup_error == "UserDeactivatedBanError" and acc.backup_created_at == NOW  # how long it lived is kept
    assert AccountEventType.BACKUP_LOST.value in await events(db, acc.id)
    assert await bs.failover(db, acc) is False  # nothing to take over with


async def test_failover_refuses_a_backup_of_another_account(db, new_client) -> None:
    acc = await account(db, status=AccountStatus.DEAD, backup_session_enc=crypto.encrypt("BACKUP"))
    new_client.client = FakeNew(me_id=999)
    assert await bs.failover(db, acc) is False and acc.status == AccountStatus.DEAD


# ---- looking after it ----


async def test_the_daily_check_keeps_a_live_backup_and_retries_the_confirmation(db, new_client) -> None:
    acc = await account(db, backup_session_enc=crypto.encrypt("BACKUP"), backup_auth_hash=555, backup_confirmed=False,
                        backup_error="FLOOD_WAIT")  # fmt: skip
    new_client.client = FakeNew(session="BACKUP-2")
    main = FakeMain()  # now old enough to confirm
    assert await bs.check_backup(db, acc, main=main) is True
    assert acc.backup_confirmed is True and acc.backup_error is None and acc.backup_checked_at is not None
    assert crypto.decrypt(acc.backup_session_enc) == "BACKUP-2"
    assert main.asked(ChangeAuthorizationSettingsRequest)[0].hash == 555


async def test_the_check_records_a_backup_telegram_ended_but_not_a_network_hiccup(db, new_client) -> None:
    acc = await account(db, backup_session_enc=crypto.encrypt("BACKUP"), backup_created_at=NOW - timedelta(hours=2))
    new_client.client = FakeNew(me_error=ConnectionError("net"))
    assert await bs.check_backup(db, acc) is True and bs.has_backup(acc)  # no verdict
    new_client.client = FakeNew(me_error=tg_errors.AuthKeyUnregisteredError(None))
    assert await bs.check_backup(db, acc) is False and not bs.has_backup(acc)
    assert acc.backup_error == "AuthKeyUnregisteredError" and AccountEventType.BACKUP_LOST.value in await events(
        db, acc.id
    )
    assert not bs.may_recreate(
        acc, NOW
    )  # it lived two hours: not made again by itself (a "new login" notice each time)
    acc.backup_created_at = NOW - timedelta(days=4)
    assert bs.may_recreate(acc, NOW)  # one that lived days was a real backup: make a new one


async def test_what_the_worker_picks_up(db) -> None:
    now = datetime.now(UTC)
    dead_with = await account(db, n=1, status=AccountStatus.DEAD, backup_session_enc="x")
    await account(db, n=2, status=AccountStatus.DEAD)  # dead without a backup: nothing to do
    stale = await account(db, n=3, backup_session_enc="x", backup_checked_at=now - timedelta(days=2))
    never = await account(db, n=4, backup_session_enc="x")
    await account(db, n=5, backup_session_enc="x", backup_confirmed=True, backup_checked_at=now - timedelta(hours=3))
    await account(db, n=6, backup_session_enc="x", last_error=bs.ADMIN_DISABLED)  # switched off by an admin
    await account(db, n=7)  # no backup
    assert await bs.due_failovers(db) == [dead_with.id]
    assert set(await bs.due_checks(db, now)) == {stale.id, never.id}
    risky = await account(
        db, n=8, backup_session_enc="x", backup_confirmed=False, backup_checked_at=now - timedelta(minutes=20)
    )
    calm = await account(
        db, n=9, backup_session_enc="x", backup_confirmed=True, backup_checked_at=now - timedelta(minutes=20)
    )
    assert risky.id in await bs.due_checks(db, now) and calm.id not in await bs.due_checks(
        db, now
    )  # unconfirmed: every 15 min


# ---- the panel ----


class FakePool:
    def __init__(self):
        self.jobs = []

    async def enqueue_job(self, function, *args, _job_id=None, _defer_by=None):
        self.jobs.append((function, args, _job_id, _defer_by))


@pytest.fixture
async def api(db):
    owner = User(email="own@x.io")
    other = User(email="oth@x.io")
    db.add_all([owner, other])
    await db.flush()

    def acct(user, i, **kw):
        return TgAccount(user_id=user.id, tg_user_id=i, session_enc=crypto.encrypt("S"), **kw)

    plain, backed, dead, foreign = (
        acct(owner, 1), acct(owner, 2, backup_session_enc=crypto.encrypt("B"), backup_auth_hash=42,
                             backup_confirmed=True, backup_created_at=NOW), acct(owner, 3, status=AccountStatus.DEAD),
        acct(other, 4),
    )  # fmt: skip
    db.add_all([plain, backed, dead, foreign])
    await db.commit()
    app = create_app()
    pool = FakePool()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_queue] = lambda: Queue(pool)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    headers = {"Authorization": f"Bearer {create_access_token(owner.id, owner.role)}"}
    async with httpx.AsyncClient(transport=transport, base_url="http://t", headers=headers) as client:
        yield SimpleNamespace(c=client, pool=pool, plain=plain, backed=backed, dead=dead, foreign=foreign, db=db)


async def act(w, action, ids, **kw):
    return await w.c.post("/api/v1/accounts/actions", json={"ids": ids, "action": action, **kw})


async def test_accounts_show_whether_they_have_a_backup(api) -> None:
    w = api
    rows = {a["id"]: a for a in (await w.c.get("/api/v1/accounts")).json()["items"]}
    assert rows[w.plain.id]["has_backup_session"] is False
    backed = rows[w.backed.id]
    assert backed["has_backup_session"] is True and backed["backup_confirmed"] is True
    assert "backup_session_enc" not in backed and "backup_auth_hash" not in backed  # never sent to the panel


async def test_creating_backups_is_queued_one_account_after_another(api) -> None:
    w = api
    r = await act(w, "backup_create", [w.plain.id, w.backed.id, w.dead.id, w.foreign.id, 9999])
    skipped = {s["id"]: s["code"] for s in r.json()["skipped"]}
    assert r.json()["done"] == [w.plain.id]
    assert skipped == {
        w.backed.id: "BACKUP_EXISTS",
        w.dead.id: "ACCOUNT_NOT_ACTIVE",
        w.foreign.id: "NOT_FOUND",
        9999: "NOT_FOUND",
    }
    assert [(j[0], j[1]) for j in w.pool.jobs] == [("backup_session_create", (w.plain.id, False))]
    w.pool.jobs.clear()
    second = await act(
        w, "backup_create", [w.plain.id, w.backed.id], replace=True
    )  # replacing an existing one is allowed
    assert second.json()["done"] == [w.plain.id, w.backed.id]
    assert [j[1] for j in w.pool.jobs] == [(w.plain.id, True), (w.backed.id, True)]
    assert w.pool.jobs[0][3] is None and w.pool.jobs[1][3] > 0  # staggered


async def test_checking_and_removing_a_backup(api) -> None:
    w = api
    r = await act(w, "backup_check", [w.plain.id, w.backed.id])
    assert r.json()["done"] == [w.backed.id] and r.json()["skipped"] == [{"id": w.plain.id, "code": "NO_BACKUP"}]
    assert w.pool.jobs[-1][:2] == ("backup_session_check", (w.backed.id,))
    removed = await act(w, "backup_remove", [w.backed.id, w.plain.id])
    assert removed.json()["done"] == [w.backed.id] and removed.json()["skipped"][0]["code"] == "NO_BACKUP"
    await w.db.refresh(w.backed)
    assert w.backed.backup_session_enc is None and w.backed.backup_auth_hash is None
    assert w.pool.jobs[-1][:2] == ("backup_session_drop", (w.backed.id, 42))  # ended in Telegram too, by its hash
    assert AccountEventType.BACKUP_REMOVED.value in await events(w.db, w.backed.id)


async def test_a_dead_account_can_take_its_backup_at_once_by_the_owners_request(api) -> None:
    w = api
    w.backed.status = AccountStatus.DEAD  # the main session died; the automatic step may not have run yet
    await w.db.commit()
    r = await act(w, "backup_failover", [w.backed.id, w.plain.id, w.dead.id])
    skipped = {s["id"]: s["code"] for s in r.json()["skipped"]}
    assert r.json()["done"] == [w.backed.id]
    assert skipped == {w.plain.id: "NO_BACKUP", w.dead.id: "NO_BACKUP"}  # nothing to switch to
    assert w.pool.jobs[-1][:2] == ("session_failover", (w.backed.id,))
    w.backed.status = AccountStatus.ACTIVE  # a working account has no need of its backup
    await w.db.commit()
    again = await act(w, "backup_failover", [w.backed.id])
    assert again.json()["skipped"] == [{"id": w.backed.id, "code": "ACCOUNT_NOT_DEAD"}]


# ---- ADR-055: every account keeps a backup made with our api_id ----


async def test_a_new_backup_is_ours_and_clears_its_due_time(db, new_client) -> None:
    acc = await account(db, api_id=8, backup_due_at=NOW)
    await bs.create_backup(db, FakeMain(), acc)
    assert acc.backup_api_id == bs.get_settings().tg_default_api_id and acc.backup_due_at is None


async def test_the_accounts_due_for_a_backup(db) -> None:
    now = datetime.now(UTC)
    fresh = await account(db, n=1)  # none yet: due at once
    later = await account(db, n=2, tg_user_id=2, backup_due_at=now + timedelta(hours=3))  # the main one is young
    iphone_old = await account(db, n=3, tg_user_id=3, api_id=8, backup_session_enc=crypto.encrypt("B"))
    android_old = await account(db, n=4, tg_user_id=4, api_id=6, backup_session_enc=crypto.encrypt("B"))
    ours = await account(db, n=5, tg_user_id=5, api_id=8, backup_session_enc=crypto.encrypt("B"), backup_api_id=1)
    refused = await account(db, n=6, tg_user_id=6, backup_session_enc=crypto.encrypt("B"), pay_via_backup=True)
    off = await account(db, n=7, tg_user_id=7, status=AccountStatus.PAUSED, last_error="ADMIN_DISABLED")
    due = set(await bs.due_creations(db, now, limit=50))
    assert due == {fresh.id, iphone_old.id, refused.id}  # an old copy of an iPhone app cannot pay: replaced
    assert not {later.id, android_old.id, ours.id, off.id} & due
    assert bs.is_ios(iphone_old) and bs.is_ios(
        await account(db, n=8, tg_user_id=8, device={"device_model": "iPad Air"})
    )


async def test_after_a_failover_the_account_speaks_as_our_app_and_a_new_backup_is_planned(db, new_client) -> None:
    iphone = {"device_model": "iPhone 13 Pro", "lang_code": "es"}
    saved = crypto.encrypt("BACKUP")
    acc = await account(db, status=AccountStatus.DEAD, api_id=8, device=iphone, backup_api_id=12345,
                        backup_session_enc=saved, backup_confirmed=True, pay_via_backup=True)  # fmt: skip
    assert await bs.failover(db, acc) is True
    assert acc.api_id == 12345 and acc.device["device_model"] == "Telebot" and acc.device["lang_code"] == "es"
    assert not acc.pay_via_backup and acc.backup_due_at is not None and acc.backup_api_id is None


async def test_a_lost_backup_is_made_again_at_once_or_in_a_day(db) -> None:
    long_ago = await account(
        db, n=1, backup_session_enc=crypto.encrypt("B"), backup_created_at=NOW - timedelta(days=10)
    )
    bs.lost(db, long_ago, "AuthKeyUnregisteredError")
    assert long_ago.backup_due_at <= datetime.now(UTC)
    just_now = await account(db, n=2, tg_user_id=2, backup_session_enc=crypto.encrypt("B"),
                             backup_created_at=datetime.now(UTC))  # fmt: skip
    bs.lost(db, just_now, "AuthKeyUnregisteredError")  # Telegram keeps ending it: no daily "new login" spam
    assert just_now.backup_due_at > datetime.now(UTC) + timedelta(hours=23)
