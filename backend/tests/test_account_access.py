from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl.functions.account import GetAuthorizationsRequest, ResetAuthorizationRequest
from telethon.tl.types import User as TgUser

from app.api.deps import get_redis, get_result_store, get_throttle
from app.api.queue import Queue, get_queue
from app.core import crypto
from app.db.session import get_db
from app.main import create_app
from app.models import AccountEvent, AuditLog, TgAccount, User
from app.models.enums import AccountEventType, AccountStatus, ProblemType, UserRole
from app.services.analytics.problems import detect
from app.services.auth import Throttle
from app.services.job_results import ResultStore
from app.services.telegram.access import (
    TELEGRAM_SERVICE_ID,
    AccessError,
    find_code,
    list_sessions,
    reset_session,
    run_access,
    telegram_messages,
)
from app.services.telegram.premium import add_months, track_premium

from app.core.security import create_access_token  # isort: skip
from tests.test_auth import FakeCounter  # isort: skip

NOW = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)


# ---- codes ----


def test_find_code():
    assert find_code("Login code: 12345. Do not give this code to anyone") == "12345"
    assert find_code("Код для входу в Telegram: 654321. Нікому не повідомляйте") == "654321"
    assert find_code("Your number +380501112233 was used") is None  # part of a longer number
    assert find_code("New login from Chrome") is None
    assert find_code(None) is None


def msg(i, text, minutes=0):
    return SimpleNamespace(id=i, message=text, date=NOW - timedelta(minutes=minutes))


class CodesClient:
    """The session has not met the Telegram chat yet: it is found among the dialogs."""

    def __init__(self, messages, known=False):
        self.messages, self.known, self.asked = messages, known, None

    async def get_input_entity(self, peer):
        if not self.known:
            raise ValueError("not cached")
        return "peer-777000"

    async def iter_dialogs(self, limit):
        for entity in (TgUser(id=42), TgUser(id=TELEGRAM_SERVICE_ID)):
            yield SimpleNamespace(entity=entity, input_entity=f"peer-{entity.id}")

    async def get_messages(self, peer, limit):
        self.asked = peer
        return self.messages[:limit]


async def test_telegram_messages_newest_first_with_codes():
    client = CodesClient([msg(3, "Login code: 11111"), msg(2, ""), msg(1, "Welcome to Telegram", 60)])
    got = await telegram_messages(client)
    assert client.asked == "peer-777000"
    assert [(m.message_id, m.code) for m in got] == [(3, "11111"), (1, None)]  # empty service messages are skipped


async def test_no_telegram_chat_no_messages():
    class Nothing(CodesClient):
        async def iter_dialogs(self, limit):
            for entity in (TgUser(id=42),):
                yield SimpleNamespace(entity=entity, input_entity="x")

    assert await telegram_messages(Nothing([msg(1, "Login code: 22222")])) == []


# ---- sessions ----


def authorization(h, current=False, active_min=0, **kw):
    base = dict(
        hash=h, current=current, device_model="Pixel 8", platform="Android", system_version="14",
        app_name="Telegram Android", app_version="11.2", date_created=NOW - timedelta(days=3),
        date_active=NOW - timedelta(minutes=active_min), ip="203.0.113.7", country="Berlin, Germany", region="",
    )  # fmt: skip
    return SimpleNamespace(**{**base, **kw})


class SessionsClient:
    def __init__(self, *auths, reset_error=None):
        self.auths, self.reset_error, self.resets = list(auths), reset_error, []

    async def __call__(self, request):
        if isinstance(request, GetAuthorizationsRequest):
            return SimpleNamespace(authorizations=self.auths)
        if isinstance(request, ResetAuthorizationRequest):
            if self.reset_error:
                raise self.reset_error
            self.resets.append(request.hash)
            return True
        raise AssertionError(request)


async def test_sessions_ours_first_and_its_ip_hidden():
    client = SessionsClient(
        authorization(1, active_min=50), authorization(2, current=True, active_min=90), authorization(3, active_min=5)
    )
    sessions = await list_sessions(client)
    assert [s.hash for s in sessions] == [2, 3, 1]
    assert sessions[0].ip is None and sessions[1].ip == "203.0.113.7"  # the proxy address is a secret
    assert sessions[1].country_code == "DE" and sessions[1].app == "Telegram Android 11.2"


async def test_reset_session_rules():
    client = SessionsClient(authorization(1, current=True), authorization(2))
    await reset_session(client, 2)
    assert client.resets == [2]
    with pytest.raises(AccessError) as e:
        await reset_session(client, 1)
    assert e.value.code == "SESSION_IS_CURRENT"
    with pytest.raises(AccessError) as e:
        await reset_session(client, 99)
    assert e.value.code == "SESSION_NOT_FOUND"
    fresh = tg_errors.FreshResetAuthorisationForbiddenError(request=None)
    with pytest.raises(AccessError) as e:
        await reset_session(SessionsClient(authorization(1, current=True), authorization(2), reset_error=fresh), 2)
    assert e.value.code == "SESSION_TOO_FRESH"
    gone_error = tg_errors.HashInvalidError(None)
    gone = SessionsClient(authorization(1, current=True), authorization(2), reset_error=gone_error)
    with pytest.raises(AccessError) as e:
        await reset_session(gone, 2)
    assert e.value.code == "SESSION_NOT_FOUND"


# ---- Premium ----


def test_track_premium():
    account = TgAccount(is_premium=False)
    track_premium(account, True, NOW)
    assert account.premium_since == NOW and account.is_premium
    account.premium_until = NOW + timedelta(days=30)
    track_premium(account, True, NOW + timedelta(days=1))  # still on: nothing moves
    assert account.premium_since == NOW and account.premium_until == NOW + timedelta(days=30)
    track_premium(account, False, NOW + timedelta(days=31))
    assert (account.premium_since, account.premium_until, account.is_premium) == (None, None, False)


def test_add_months():
    assert add_months(datetime(2026, 1, 31, tzinfo=UTC), 1) == datetime(2026, 2, 28, tzinfo=UTC)
    assert add_months(datetime(2026, 11, 8, tzinfo=UTC), 3) == datetime(2027, 2, 8, tzinfo=UTC)
    assert add_months(datetime(2026, 12, 15, tzinfo=UTC), 12) == datetime(2027, 12, 15, tzinfo=UTC)


# ---- API ----


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, object] = {}

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.data:
            return None
        self.data[key] = value
        return True

    async def get(self, key):
        return self.data.get(key)


class FakePool:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, tuple, str | None]] = []

    async def enqueue_job(self, function, *args, _job_id=None):
        self.jobs.append((function, args, _job_id))


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db):
    owner = User(email="owner@x.io", role=UserRole.OWNER)
    admin = User(email="admin@x.io", role=UserRole.ADMIN)
    anna, bob = User(email="anna@x.io"), User(email="bob@x.io")
    db.add_all([owner, admin, anna, bob])
    await db.flush()
    acc = TgAccount(user_id=anna.id, tg_user_id=1, session_enc=crypto.encrypt("S"), is_premium=True)
    dead = TgAccount(user_id=anna.id, tg_user_id=2, session_enc=crypto.encrypt("S"), status=AccountStatus.DEAD)
    plain = TgAccount(user_id=anna.id, tg_user_id=3, session_enc=crypto.encrypt("S"))
    db.add_all([acc, dead, plain])
    await db.commit()

    app = create_app()
    pool, redis = FakePool(), FakeRedis()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_queue] = lambda: Queue(pool)
    app.dependency_overrides[get_throttle] = lambda: Throttle(FakeCounter())
    app.dependency_overrides[get_result_store] = lambda: ResultStore(redis)
    app.dependency_overrides[get_redis] = lambda: redis
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield SimpleNamespace(c=client, db=db, pool=pool, redis=redis, owner=owner, admin=admin, anna=anna, bob=bob,
                              acc=acc, dead=dead, plain=plain)  # fmt: skip


async def audits(db, action):
    return list(await db.scalars(select(AuditLog).where(AuditLog.action == action)))


async def test_codes_for_the_accounts_owner_and_private_results(world):
    w = world
    r = await w.c.post(f"/api/v1/accounts/{w.acc.id}/telegram/codes", headers=auth(w.anna))
    assert r.status_code == 202 and r.json()["status"] == "pending"
    rid = r.json()["id"]
    assert w.pool.jobs[-1][0] == "account_access" and w.pool.jobs[-1][1] == ("tg_codes", rid)

    store = ResultStore(w.redis)
    await store.finish("tg_codes", rid, items=[{"message_id": 5, "date": NOW.isoformat(), "text": "Login code: 12345",
                                                "code": "12345"}])  # fmt: skip
    body = (await w.c.get(f"/api/v1/accounts/telegram/codes/{rid}", headers=auth(w.anna))).json()
    assert body["status"] == "done" and body["items"][0]["code"] == "12345"
    assert (await w.c.get(f"/api/v1/accounts/telegram/codes/{rid}", headers=auth(w.bob))).status_code == 404

    assert (await w.c.post(f"/api/v1/accounts/{w.acc.id}/telegram/codes", headers=auth(w.bob))).status_code == 404
    r = await w.c.post(f"/api/v1/accounts/{w.dead.id}/telegram/codes", headers=auth(w.anna))
    assert r.status_code == 409 and r.json()["code"] == "ACCOUNT_NOT_ACTIVE"

    await w.c.post(f"/api/v1/accounts/{w.acc.id}/telegram/codes", headers=auth(w.anna))  # re-read while watching
    assert len(await audits(w.db, "account.telegram_codes")) == 1  # one entry per 10 minutes


async def test_the_owner_of_the_service_reads_any_account_but_admins_do_not(world):
    w = world
    path = f"/api/v1/admin/accounts/{w.acc.id}/telegram/codes"
    assert (await w.c.post(path, headers=auth(w.admin))).status_code == 403
    r = await w.c.post(path, headers=auth(w.owner))
    assert r.status_code == 202
    entry = (await audits(w.db, "account.telegram_codes"))[0]
    assert entry.actor_user_id == w.owner.id and entry.target_id == w.acc.id
    assert entry.data["account_user_id"] == w.anna.id
    rid = r.json()["id"]
    assert (await w.c.get(f"/api/v1/accounts/telegram/codes/{rid}", headers=auth(w.owner))).status_code == 200
    assert (await w.c.get(f"/api/v1/accounts/telegram/codes/{rid}", headers=auth(w.anna))).status_code == 404

    r = await w.c.post(f"/api/v1/admin/accounts/{w.acc.id}/telegram/sessions/reset", json={"hash": "-12"},
                       headers=auth(w.owner))  # fmt: skip
    assert r.status_code == 202 and w.pool.jobs[-1][1][0] == "tg_session_reset"


async def test_session_reset_job_records_who_ended_what(world):
    w = world
    client = SessionsClient(authorization(1, current=True), authorization(-12, app_name="Telegram Desktop"))
    data = {"user_id": w.owner.id, "account_id": w.acc.id, "hash": "-12", "ip": "198.51.100.1"}
    assert await run_access(w.db, client, w.acc, "tg_session_reset", data) == {}
    await w.db.commit()
    assert client.resets == [-12]
    event = await w.db.scalar(select(AccountEvent).where(AccountEvent.type == AccountEventType.SESSION_RESET))
    assert event.data["by_user_id"] == w.owner.id and event.data["place"] == "Berlin, Germany"
    entry = (await audits(w.db, "account.session_reset"))[0]
    assert entry.actor_user_id == w.owner.id and entry.data["account_user_id"] == w.anna.id

    listed = await run_access(w.db, client, w.acc, "tg_sessions", data)
    assert listed["items"][0]["current"] is True and listed["items"][1]["hash"] == "-12"


async def test_premium_term(world):
    w = world
    w.acc.premium_since = datetime.now(UTC) - timedelta(days=2)
    await w.db.commit()
    r = await w.c.put(f"/api/v1/accounts/{w.acc.id}/premium", json={"months": 1}, headers=auth(w.anna))
    assert r.status_code == 200
    assert datetime.fromisoformat(r.json()["premium_until"]) == add_months(w.acc.premium_since, 1)

    until = (datetime.now(UTC) + timedelta(days=10)).replace(microsecond=0)
    r = await w.c.put(f"/api/v1/accounts/{w.acc.id}/premium", json={"until": until.isoformat()}, headers=auth(w.anna))
    assert datetime.fromisoformat(r.json()["premium_until"]) == until
    r = await w.c.put(f"/api/v1/accounts/{w.acc.id}/premium", json={}, headers=auth(w.anna))
    assert r.json()["premium_until"] is None

    far = (datetime.now(UTC) + timedelta(days=900)).isoformat()
    r = await w.c.put(f"/api/v1/accounts/{w.acc.id}/premium", json={"until": far}, headers=auth(w.anna))
    assert r.status_code == 422 and r.json()["code"] == "PREMIUM_TERM_INVALID"
    r = await w.c.put(f"/api/v1/accounts/{w.plain.id}/premium", json={"months": 1}, headers=auth(w.anna))
    assert r.status_code == 409 and r.json()["code"] == "PREMIUM_NOT_ACTIVE"
    r = await w.c.put(f"/api/v1/accounts/{w.acc.id}/premium", json={"months": 1}, headers=auth(w.bob))
    assert r.status_code == 404


async def test_premium_ending_soon_filter_and_problem(world):
    w = world
    w.acc.premium_until = datetime.now(UTC) + timedelta(days=2)
    await w.db.commit()
    r = await w.c.get("/api/v1/accounts", params={"premium_expiring": "true"}, headers=auth(w.anna))
    assert [a["id"] for a in r.json()["items"]] == [w.acc.id]
    found = [f for f in await detect(w.db, datetime.now(UTC)) if f.type == ProblemType.PREMIUM_EXPIRING]
    assert [(f.user_id, f.account_id) for f in found] == [(w.anna.id, w.acc.id)]

    w.acc.premium_until = datetime.now(UTC) + timedelta(days=20)
    await w.db.commit()
    assert not [f for f in await detect(w.db, datetime.now(UTC)) if f.type == ProblemType.PREMIUM_EXPIRING]
