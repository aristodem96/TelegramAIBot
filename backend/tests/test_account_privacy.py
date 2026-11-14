"""Profile photos and privacy of an account: delete all photos, hide the number, forbid calls (owner 2026-11-14)."""

import contextlib
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl.functions.account import GetPrivacyRequest, SetPrivacyRequest
from telethon.tl.functions.photos import DeletePhotosRequest, GetUserPhotosRequest
from telethon.tl.types import (
    InputPrivacyKeyAddedByPhone,
    InputPrivacyKeyPhoneCall,
    InputPrivacyKeyPhoneNumber,
    InputPrivacyValueAllowAll,
    InputPrivacyValueAllowContacts,
    InputPrivacyValueDisallowAll,
    PrivacyValueAllowAll,
    PrivacyValueAllowContacts,
    PrivacyValueDisallowAll,
)

from app.api.queue import Queue, get_queue
from app.core import crypto
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import AccountEvent, TgAccount, User
from app.models.enums import AccountEventType, AccountStatus
from app.services.telegram import account_privacy as ap
from app.workers import tg_worker


class FakeTg:
    """A Telegram account with photos and privacy settings, answering the requests of the service."""

    def __init__(self, photos=3, phone=None, calls=None):
        self.photos = [SimpleNamespace(id=i, access_hash=i * 7, file_reference=b"r") for i in range(photos)]
        self.rules = {
            InputPrivacyKeyPhoneNumber: phone or [PrivacyValueAllowContacts()],
            InputPrivacyKeyPhoneCall: calls or [PrivacyValueAllowAll()],
            InputPrivacyKeyAddedByPhone: [PrivacyValueAllowAll()],
        }
        self.requests = []

    async def __call__(self, request):
        self.requests.append(request)
        if isinstance(request, GetUserPhotosRequest):
            return SimpleNamespace(photos=list(self.photos[: request.limit]))
        if isinstance(request, DeletePhotosRequest):
            gone = {p.id for p in request.id}
            self.photos = [p for p in self.photos if p.id not in gone]
            return list(gone)
        if isinstance(request, SetPrivacyRequest):
            rule = request.rules[0]
            self.rules[type(request.key)] = [
                {
                    InputPrivacyValueDisallowAll: PrivacyValueDisallowAll,
                    InputPrivacyValueAllowContacts: PrivacyValueAllowContacts,
                    InputPrivacyValueAllowAll: PrivacyValueAllowAll,
                }[type(rule)]()
            ]
            return SimpleNamespace(rules=self.rules[type(request.key)])
        if isinstance(request, GetPrivacyRequest):
            return SimpleNamespace(rules=self.rules[type(request.key)])
        raise AssertionError(request)


async def test_every_photo_is_deleted_page_by_page() -> None:
    tg = FakeTg(photos=130)  # more than one page
    assert await ap.clear_photos(tg) == 130 and tg.photos == []
    assert await ap.clear_photos(FakeTg(photos=0)) == 0  # nothing to delete is fine


async def test_the_number_is_hidden_from_everyone_and_findable_only_by_contacts() -> None:
    tg = FakeTg()
    assert await ap.read_privacy(tg) == (False, False)  # Telegram's defaults: contacts see it, calls allowed
    await ap.apply_privacy(tg, hide_phone=True, block_calls=None)
    assert await ap.read_privacy(tg) == (True, False)  # the calls setting was not touched
    assert isinstance(tg.rules[InputPrivacyKeyAddedByPhone][0], PrivacyValueAllowContacts)  # no search by the number
    await ap.apply_privacy(tg, hide_phone=None, block_calls=True)
    assert await ap.read_privacy(tg) == (True, True)
    await ap.apply_privacy(tg, hide_phone=False, block_calls=False)  # put back
    assert await ap.read_privacy(tg) == (False, False)
    assert isinstance(tg.rules[InputPrivacyKeyAddedByPhone][0], PrivacyValueAllowAll)


async def test_nothing_is_set_when_nothing_is_asked() -> None:
    tg = FakeTg()
    await ap.apply_privacy(tg, hide_phone=None, block_calls=None)
    assert not any(isinstance(r, SetPrivacyRequest) for r in tg.requests)


# ---- the job and the API ----


@pytest.fixture
async def world(db):
    owner, other = User(email="o@x.io"), User(email="x@x.io")
    db.add_all([owner, other])
    await db.flush()
    ok = TgAccount(user_id=owner.id, tg_user_id=1, session_enc=crypto.encrypt("S"))
    ok2 = TgAccount(user_id=owner.id, tg_user_id=2, session_enc=crypto.encrypt("S"))
    dead = TgAccount(user_id=owner.id, tg_user_id=3, session_enc=crypto.encrypt("S"), status=AccountStatus.DEAD)
    foreign = TgAccount(user_id=other.id, tg_user_id=4, session_enc=crypto.encrypt("S"))
    db.add_all([ok, ok2, dead, foreign])
    await db.commit()

    class Pool:
        def __init__(self):
            self.jobs = []

        async def enqueue_job(self, function, *args, _job_id=None, _defer_by=None):
            self.jobs.append((function, args, _job_id, _defer_by))

    pool = Pool()
    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_queue] = lambda: Queue(pool)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    headers = {"Authorization": f"Bearer {create_access_token(owner.id, owner.role)}"}
    async with httpx.AsyncClient(transport=transport, base_url="http://t", headers=headers) as client:
        yield SimpleNamespace(c=client, pool=pool, ok=ok, ok2=ok2, dead=dead, foreign=foreign, db=db)


async def test_the_api_queues_the_steps_one_account_after_another_and_skips_what_cannot_take_them(world):
    w = world
    ids = [w.ok.id, w.ok2.id, w.dead.id, w.foreign.id, 9999]
    r = await w.c.post("/api/v1/accounts/privacy", json={"ids": ids, "hide_phone": True, "block_calls": True})
    assert r.status_code == 200, r.text
    assert r.json()["done"] == [w.ok.id, w.ok2.id]
    assert {s["id"]: s["code"] for s in r.json()["skipped"]} == {
        w.dead.id: "ACCOUNT_NOT_ACTIVE",
        w.foreign.id: "NOT_FOUND",
        9999: "NOT_FOUND",
    }
    first, second = w.pool.jobs
    assert first[:2] == ("account_privacy", (w.ok.id, True, True)) and first[3] is None
    assert second[3] and second[3] > 0  # the second account waits: the same change on many at once looks automated
    w.pool.jobs.clear()
    cleared = await w.c.post("/api/v1/accounts/photos/clear", json={"ids": [w.ok.id]})
    assert cleared.json()["done"] == [w.ok.id] and w.pool.jobs[0][:2] == ("account_photos_clear", (w.ok.id,))
    w.pool.jobs.clear()
    read = await w.c.post("/api/v1/accounts/privacy", json={"ids": [w.ok.id]})  # no change asked: just read the state
    assert w.pool.jobs[0][:2] == ("account_privacy", (w.ok.id, None, None)) and read.json()["done"] == [w.ok.id]
    assert (await w.c.post("/api/v1/accounts/privacy", json={"ids": []})).status_code == 422


class OnePool:
    def __init__(self, client, error=None):
        self.client_, self.error = client, error

    @contextlib.asynccontextmanager
    async def client(self, account, urgent=False):
        if self.error:
            raise self.error
        yield self.client_


@pytest.fixture
def worker(world, monkeypatch):
    @contextlib.asynccontextmanager
    async def factory():
        yield world.db

    monkeypatch.setattr(tg_worker, "SessionFactory", factory)
    return world


async def test_the_job_applies_reads_back_and_remembers_what_telegram_really_has(worker):
    w = worker
    tg = FakeTg()
    out = await tg_worker.account_privacy_job({"pool": OnePool(tg)}, w.ok.id, True, True)
    assert out == "phone_hidden=True calls_blocked=True"
    await w.db.refresh(w.ok)
    assert (w.ok.phone_hidden, w.ok.calls_blocked) == (True, True) and w.ok.privacy_checked_at is not None
    events = list(await w.db.scalars(select(AccountEvent.type).where(AccountEvent.account_id == w.ok.id)))
    assert AccountEventType.PRIVACY_CHANGED in events
    again = await tg_worker.account_privacy_job(
        {"pool": OnePool(tg)}, w.ok.id, None, None
    )  # a plain look: no new event
    assert again == "phone_hidden=True calls_blocked=True"
    events = list(await w.db.scalars(select(AccountEvent.type).where(AccountEvent.account_id == w.ok.id)))
    assert events.count(AccountEventType.PRIVACY_CHANGED) == 1


async def test_the_photo_job_clears_and_records_how_many(worker):
    w = worker
    out = await tg_worker.account_photos_clear({"pool": OnePool(FakeTg(photos=4))}, w.ok.id)
    assert out == "cleared 4"
    event = await w.db.scalar(select(AccountEvent).where(AccountEvent.type == AccountEventType.PHOTOS_CLEARED))
    assert event.data == {"count": 4}


async def test_a_dead_session_or_a_busy_account_is_handled_not_crashed(worker):
    from arq import Retry

    w = worker
    dead = OnePool(None, tg_errors.AuthKeyUnregisteredError(request=None))
    assert (await tg_worker.account_photos_clear({"pool": dead}, w.ok.id)).startswith("failed")
    assert await tg_worker.account_photos_clear({"pool": OnePool(FakeTg())}, w.dead.id) == "noop"  # a dead account
    flood = OnePool(None, tg_errors.FloodWaitError(None, capture=30))
    with pytest.raises(Retry):
        await tg_worker.account_privacy_job({"pool": flood}, w.ok.id, True, None)
