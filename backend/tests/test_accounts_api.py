import io
import json
import os
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select
from telethon.crypto import AuthKey
from telethon.sessions import SQLiteSession

from app.api.deps import get_login_store, get_throttle
from app.api.queue import Queue, get_queue
from app.core import crypto
from app.db.session import get_db
from app.main import create_app
from app.models import AccountEvent, AccountImportItem, Chat, Post, Publication, TgAccount, User
from app.models.enums import AccountEventType, AccountStatus, ChatType, ImportItemStatus, PublicationStatus
from app.services.auth import Throttle
from app.services.telegram import accounts as acc
from app.services.telegram import imports as import_service
from app.services.telegram.accounts import AccountError, PasswordRequired
from app.services.telegram.client import ProxyConfig, decrypt_proxy, encrypt_proxy
from app.services.telegram.imports import ImportBatchError, Upload

from app.core.security import create_access_token  # isort: skip
from tests.test_auth import FakeCounter  # isort: skip


class FakePool:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, tuple, str | None]] = []
        self.fail = False

    async def enqueue_job(self, function, *args, _job_id=None):
        if self.fail:
            raise ConnectionError("redis is down")
        self.jobs.append((function, args, _job_id))


def make_session(tmp_path: Path, name: str = "acc") -> bytes:
    path = tmp_path / f"{name}.session"
    s = SQLiteSession(str(path))
    s.set_dc(2, "149.154.167.51", 443)
    s.auth_key = AuthKey(os.urandom(256))
    s.save()
    s.close()
    return path.read_bytes()


def make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


@pytest.fixture
async def world(db, monkeypatch):
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()

    def acct(user, i, **kw) -> TgAccount:
        return TgAccount(user_id=user.id, tg_user_id=i, session_enc=crypto.encrypt("S"), **kw)

    a1 = acct(
        a, 1, username="alice", first_name="Alice", phone="+380501112233", is_premium=True, device={"lang_code": "es"}
    )
    a2 = acct(a, 2, username="bob", first_name="Bob", status=AccountStatus.PAUSED)
    a3 = acct(a, 3, username="dead", status=AccountStatus.DEAD)
    b1 = acct(b, 4, username="mallory")
    db.add_all([a1, a2, a3, b1])
    await db.commit()

    app = create_app()
    pool, counter = FakePool(), FakeCounter()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_queue] = lambda: Queue(pool)
    app.dependency_overrides[get_throttle] = lambda: Throttle(counter)
    app.dependency_overrides[get_login_store] = lambda: object()  # the Telegram calls are replaced below
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type("W", (), dict(c=client, a=a, b=b, a1=a1, a2=a2, a3=a3, b1=b1, pool=pool, counter=counter, db=db))


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


# --- list, details ---


async def test_country_filter_and_counts(world):
    w = world
    w.a1.phone_country, w.a2.phone_country, w.b1.phone_country = "UA", "DE", "UA"
    await w.db.commit()

    async def ids(**params):
        r = await w.c.get("/api/v1/accounts", params=params, headers=auth(w.a))
        return [x["id"] for x in r.json()["items"]]

    assert await ids(country="UA") == [w.a1.id]  # not the other user's account
    assert await ids(country="de") == [w.a2.id]
    assert await ids(country="none") == [w.a3.id]
    assert (await w.c.get("/api/v1/accounts", params={"country": "UKR"}, headers=auth(w.a))).status_code == 422
    r = await w.c.get("/api/v1/accounts/countries", headers=auth(w.a))
    assert r.json() == [{"code": "DE", "accounts": 1}, {"code": "UA", "accounts": 1}, {"code": None, "accounts": 1}]
    item = (await w.c.get(f"/api/v1/accounts/{w.a1.id}", headers=auth(w.a))).json()
    assert item["phone_country"] == "UA" and item["login_country"] is None


async def test_list_filters(world):
    w = world

    async def ids(**params):
        r = await w.c.get("/api/v1/accounts", params=params, headers=auth(w.a))
        return [x["id"] for x in r.json()["items"]]

    assert await ids() == [w.a1.id, w.a2.id, w.a3.id]
    assert await ids(premium="true") == [w.a1.id]
    assert await ids(premium="false") == [w.a2.id, w.a3.id]
    assert await ids(status="dead") == [w.a3.id]
    assert await ids(q="ALI") == [w.a1.id]  # name, case-insensitive
    assert await ids(q="0501112") == [w.a1.id]  # phone
    assert await ids(q="mallory") == []  # another user's account
    assert await ids(q="%") == []  # a wildcard is just text


async def test_details_show_proxy_without_secrets(world):
    w = world
    w.a1.api_id, w.a1.api_hash_enc = 777, crypto.encrypt("SECRET-HASH-VALUE")
    w.a1.proxy_enc = encrypt_proxy(
        ProxyConfig(type="socks5", host="1.2.3.4", port=1080, username="u", password="SECRET-PW")
    )
    await w.db.commit()
    r = await w.c.get(f"/api/v1/accounts/{w.a1.id}", headers=auth(w.a))
    body = r.json()
    assert body["api_id"] == 777 and body["lang_code"] == "es" and body["has_own_api"] is True
    assert body["proxy"] == {"type": "socks5", "host": "1.2.3.4", "port": 1080, "has_auth": True}
    assert "SECRET" not in r.text


# --- connection settings ---


async def test_own_note_is_kept_found_and_cleared(world):
    w = world
    url = f"/api/v1/accounts/{w.a1.id}"
    r = await w.c.patch(url, json={"note": "  for crypto groups, warmed up  "}, headers=auth(w.a))
    assert r.status_code == 200 and r.json()["note"] == "for crypto groups, warmed up"
    found = await w.c.get("/api/v1/accounts", params={"q": "CRYPTO"}, headers=auth(w.a))
    assert [(x["id"], x["note"]) for x in found.json()["items"]] == [(w.a1.id, "for crypto groups, warmed up")]
    assert (await w.c.patch(url, json={"note": "x" * 501}, headers=auth(w.a))).status_code == 422
    assert (await w.c.patch(url, json={"note": "  "}, headers=auth(w.a))).json()["note"] is None  # empty clears


async def test_set_and_clear_own_api(world):
    w = world
    url = f"/api/v1/accounts/{w.a1.id}"
    r = await w.c.patch(url, json={"api_id": 12345, "api_hash": "0123456789abcdef"}, headers=auth(w.a))
    assert r.status_code == 200 and r.json()["api_id"] == 12345 and r.json()["has_own_api"] is True
    assert crypto.decrypt(w.a1.api_hash_enc) == "0123456789abcdef"
    assert "0123456789abcdef" not in r.text

    half = await w.c.patch(url, json={"api_id": 5}, headers=auth(w.a))
    assert (half.status_code, half.json()["code"]) == (422, "API_CREDENTIALS_INCOMPLETE")

    r = await w.c.patch(url, json={"api_id": None, "api_hash": None}, headers=auth(w.a))
    assert r.json()["has_own_api"] is False and w.a1.api_hash_enc is None


async def test_proxy_keeps_secrets_that_were_not_sent(world):
    w = world
    url = f"/api/v1/accounts/{w.a1.id}"
    proxy = {"type": "socks5", "host": "1.2.3.4", "port": 1080, "username": "u", "password": "pw1"}
    assert (await w.c.patch(url, json={"proxy": proxy}, headers=auth(w.a))).json()["proxy"]["has_auth"] is True
    # the form sends no password: the stored one stays; other fields change
    edited = {"type": "socks5", "host": "1.2.3.4", "port": 1081, "username": "u"}
    r = await w.c.patch(url, json={"proxy": edited}, headers=auth(w.a))
    stored = decrypt_proxy(w.a1.proxy_enc)
    assert r.json()["proxy"]["port"] == 1081 and stored.password == "pw1" and stored.port == 1081
    # a different user name does not inherit the old password
    other = {"type": "socks5", "host": "1.2.3.4", "port": 1081, "username": "someone-else"}
    await w.c.patch(url, json={"proxy": other}, headers=auth(w.a))
    assert decrypt_proxy(w.a1.proxy_enc).password is None
    # the other fields of the account stay untouched when only the proxy is sent
    assert w.a1.username == "alice"
    cleared = await w.c.patch(url, json={"proxy": None}, headers=auth(w.a))
    assert cleared.json()["proxy"] is None and w.a1.proxy_enc is None


async def test_a_proxy_on_the_servers_own_network_is_never_saved(world, tmp_path):
    """Only the check button refused such an address before: saved, the worker itself would knock there."""
    w = world
    saved = {"type": "socks5", "host": "1.2.3.4", "port": 1080}
    assert (await w.c.patch(f"/api/v1/accounts/{w.a1.id}", json={"proxy": saved}, headers=auth(w.a))).status_code == 200
    for host in ("127.0.0.1", "10.0.0.5", "169.254.169.254", "localhost"):
        bad = {"type": "socks5", "host": host, "port": 6379}
        edit = await w.c.patch(f"/api/v1/accounts/{w.a1.id}", json={"proxy": bad}, headers=auth(w.a))
        login = await w.c.post(
            "/api/v1/accounts/login/start", json={"phone": "+380501112233", "proxy": bad}, headers=auth(w.a)
        )
        imported = await post_import(w, [("x.session", make_session(tmp_path, "x"))], {"proxy": bad})
        for r in (edit, login, imported):
            assert (r.status_code, r.json()["code"]) == (422, "PROXY_HOST_INVALID"), (host, r.text)
    assert decrypt_proxy(w.a1.proxy_enc).host == "1.2.3.4"  # the account keeps its proxy
    assert await w.db.scalar(select(AccountImportItem.id)) is None and w.counter.data == {}  # nothing queued or counted


async def test_mtproto_proxy_needs_a_secret(world):
    w = world
    r = await w.c.patch(
        f"/api/v1/accounts/{w.a1.id}",
        json={"proxy": {"type": "mtproto", "host": "h", "port": 443}},
        headers=auth(w.a),
    )
    assert (r.status_code, r.json()["code"]) == (422, "PROXY_SECRET_REQUIRED")


async def test_update_foreign_account_is_404(world):
    w = world
    r = await w.c.patch(f"/api/v1/accounts/{w.b1.id}", json={"proxy": None}, headers=auth(w.a))
    assert r.status_code == 404


# --- limits ---


async def test_limits_for_several_accounts(world):
    w = world
    r = await w.c.post(
        "/api/v1/accounts/limits",
        json={"ids": [w.a1.id, w.a2.id], "send_interval_seconds": 120, "max_messages_per_day": 0},
        headers=auth(w.a),
    )
    assert r.status_code == 200 and len(r.json()) == 2
    for a in (w.a1, w.a2):
        assert (a.send_interval_seconds, a.max_messages_per_day, a.max_messages_per_hour) == (120, 0, None)

    # only the sent fields change; null puts a field back to the default
    await w.c.post(
        "/api/v1/accounts/limits",
        json={"ids": [w.a1.id], "max_messages_per_hour": 10, "send_interval_seconds": None},
        headers=auth(w.a),
    )
    assert (w.a1.send_interval_seconds, w.a1.max_messages_per_hour, w.a1.max_messages_per_day) == (None, 10, 0)
    assert w.a2.send_interval_seconds == 120


async def test_limits_refuse_foreign_accounts_and_change_nothing(world):
    w = world
    r = await w.c.post(
        "/api/v1/accounts/limits", json={"ids": [w.a1.id, w.b1.id], "send_interval_seconds": 5}, headers=auth(w.a)
    )
    assert (r.status_code, r.json()["code"]) == (404, "NOT_FOUND")
    assert w.a1.send_interval_seconds is None
    bad = await w.c.post(
        "/api/v1/accounts/limits", json={"ids": [w.a1.id], "max_messages_per_day": -1}, headers=auth(w.a)
    )
    assert bad.status_code == 422


# --- actions ---


async def act(w, action, ids, **extra):
    return await w.c.post("/api/v1/accounts/actions", json={"action": action, "ids": ids, **extra}, headers=auth(w.a))


async def test_background_actions_are_queued(world):
    w = world
    for action, job in (("sync", "sync_chats"), ("refresh", "account_refresh")):
        w.pool.jobs.clear()
        r = await act(w, action, [w.a1.id, w.a2.id])
        body = r.json()
        assert (body["done"], body["skipped"]) == ([w.a1.id, w.a2.id], [])
        assert [ref["id"] for ref in body["jobs"]] == [w.a1.id, w.a2.id]  # each job can be followed
        assert [(j[0], j[1]) for j in w.pool.jobs] == [(job, (w.a1.id,)), (job, (w.a2.id,))]
    w.pool.jobs.clear()
    await act(w, "spamcheck", [w.a1.id])
    assert w.pool.jobs[0][:2] == ("spam_check", (w.a1.id, "manual"))


async def test_actions_skip_what_cannot_be_done(world):
    w = world
    r = await act(w, "sync", [w.a1.id, w.a3.id, w.b1.id, 9999])
    assert r.json()["done"] == [w.a1.id]
    assert {(s["id"], s["code"]) for s in r.json()["skipped"]} == {
        (w.a3.id, "ACCOUNT_NOT_ACTIVE"),  # dead
        (w.b1.id, "NOT_FOUND"),  # another user's: the same as a missing one
        (9999, "NOT_FOUND"),
    }
    assert [j[1] for j in w.pool.jobs] == [(w.a1.id,)]


async def test_deactivate_and_reactivate(world):
    w = world
    r = await act(w, "deactivate", [w.a1.id, w.a3.id])
    assert r.json()["done"] == [w.a1.id] and r.json()["skipped"] == [{"id": w.a3.id, "code": "ACCOUNT_DEAD"}]
    assert w.a1.status == AccountStatus.DISCONNECTED

    w.pool.jobs.clear()
    r = await act(w, "reactivate", [w.a1.id, w.a2.id])
    assert r.json()["done"] == [w.a1.id] and r.json()["skipped"] == [{"id": w.a2.id, "code": "NOT_DISCONNECTED"}]
    assert w.a1.status == AccountStatus.ACTIVE
    assert [j[0] for j in w.pool.jobs] == ["account_refresh"]  # the session is checked by the worker


async def test_resume_ends_an_automatic_pause(world):
    """PeerFlood paused the account for 24 h, @SpamBot says it is free: the owner ends the pause, and the sends put
    off until its end go now. Planned sends and other delays keep their time; an admin's pause stays."""
    w = world
    now = datetime.now(UTC)
    w.a2.paused_until, w.a2.last_error = now + timedelta(hours=24), "PEER_FLOOD"
    admin_paused = TgAccount(user_id=w.a.id, tg_user_id=5, session_enc=crypto.encrypt("S"), status=AccountStatus.PAUSED,
                             paused_until=now + timedelta(hours=5), last_error=acc.ADMIN_PAUSE)  # fmt: skip
    chat, post = Chat(tg_chat_id=-1001, type=ChatType.SUPERGROUP, title="G"), Post(user_id=w.a.id, text="x")
    w.db.add_all([admin_paused, chat, post])
    await w.db.flush()

    def pub(status, code, hours):
        return Publication(user_id=w.a.id, account_id=w.a2.id, chat_id=chat.id, post_id=post.id, status=status,
                           error_code=code, scheduled_at=now + timedelta(hours=hours))  # fmt: skip

    waiting = pub(PublicationStatus.RETRY, "PEER_FLOOD", 24)
    planned = pub(PublicationStatus.PENDING, None, 2)  # a campaign's own time: not moved
    limited = pub(PublicationStatus.RETRY, "ACCOUNT_LIMIT", 1)  # the hourly limit, not the pause: not moved
    w.db.add_all([waiting, planned, limited])
    await w.db.commit()

    r = await act(w, "resume", [w.a2.id, w.a1.id, admin_paused.id, w.b1.id])
    assert r.json()["done"] == [w.a2.id]
    assert {(s["id"], s["code"]) for s in r.json()["skipped"]} == {
        (w.a1.id, "NOT_PAUSED"),
        (admin_paused.id, "PAUSED_BY_ADMIN"),
        (w.b1.id, "NOT_FOUND"),
    }
    for row in (w.a2, waiting, planned, limited, admin_paused):
        await w.db.refresh(row)
    assert (w.a2.status, w.a2.paused_until, w.a2.last_error) == (AccountStatus.ACTIVE, None, None)
    assert waiting.scheduled_at <= datetime.now(UTC)
    assert planned.scheduled_at > now + timedelta(hours=1) and limited.scheduled_at > now
    assert admin_paused.status == AccountStatus.PAUSED
    event = await w.db.scalar(select(AccountEvent).where(AccountEvent.account_id == w.a2.id))
    assert event.data == {"old": "paused", "new": "active", "reason": "manual", "cause": "PEER_FLOOD"}


async def test_delete_accounts(world, monkeypatch):
    w = world
    r = await act(w, "delete", [w.a2.id, w.b1.id])
    assert r.json()["done"] == [w.a2.id] and r.json()["skipped"][0]["code"] == "NOT_FOUND"
    assert await w.db.scalar(select(TgAccount).where(TgAccount.id == w.a2.id)) is None
    assert await w.db.scalar(select(TgAccount).where(TgAccount.id == w.b1.id)) is not None

    async def broken_log_out(*args, **kwargs):
        raise ConnectionError("no network")

    monkeypatch.setattr(acc, "client_for_account", lambda account: type("C", (), {"connect": broken_log_out})())
    r = await act(w, "delete", [w.a1.id], log_out=True)
    assert r.json()["skipped"] == [{"id": w.a1.id, "code": "LOG_OUT_FAILED"}]
    assert await w.db.scalar(select(TgAccount).where(TgAccount.id == w.a1.id)) is not None  # kept: not logged out


async def test_log_out_is_limited_to_a_few_accounts(world):
    w = world
    r = await act(w, "delete", list(range(1, 12)), log_out=True)
    assert (r.status_code, r.json()["code"]) == (422, "LOG_OUT_LIMIT")


async def test_unreachable_queue_is_503(world):
    w = world
    w.pool.fail = True
    r = await act(w, "sync", [w.a1.id])
    assert (r.status_code, r.json()["code"]) == (503, "QUEUE_UNAVAILABLE")


# --- events ---


async def test_events(world):
    w = world
    now = datetime.now(UTC)
    for i, kind in enumerate([AccountEventType.CONNECTED, AccountEventType.FLOOD_WAIT, AccountEventType.FLOOD_WAIT]):
        w.db.add(AccountEvent(account_id=w.a1.id, type=kind, data={"i": i}, created_at=now + timedelta(minutes=i)))
    w.db.add(AccountEvent(account_id=w.b1.id, type=AccountEventType.ERROR))
    await w.db.commit()
    url = f"/api/v1/accounts/{w.a1.id}/events"
    body = (await w.c.get(url, headers=auth(w.a))).json()
    assert body["total"] == 3 and [e["data"]["i"] for e in body["items"]] == [2, 1, 0]
    body = (await w.c.get(url, params={"type": "flood_wait", "limit": 1}, headers=auth(w.a))).json()
    assert body["total"] == 2 and len(body["items"]) == 1
    assert (await w.c.get(f"/api/v1/accounts/{w.b1.id}/events", headers=auth(w.a))).status_code == 404


# --- phone login ---


async def test_login_flow(world, monkeypatch):
    w = world
    calls = {}

    async def fake_start(store, user_id, phone, api_id, api_hash, proxy):
        calls["start"] = (user_id, phone, api_id, proxy)
        return "login-1"

    async def fake_complete(db, store, login_id, code=None, password=None, expected_user_id=None):
        calls["complete"] = (login_id, code, password, expected_user_id)
        if password is None and code == "2fa":
            raise PasswordRequired()
        return w.a1

    monkeypatch.setattr(acc, "start_login", fake_start)
    monkeypatch.setattr(acc, "complete_login", fake_complete)

    r = await w.c.post("/api/v1/accounts/login/start", json={"phone": "380 (50) 111-22-33"}, headers=auth(w.a))
    assert r.json() == {"login_id": "login-1"} and calls["start"] == (w.a.id, "+380501112233", None, None)

    r = await w.c.post(
        "/api/v1/accounts/login/complete", json={"login_id": "login-1", "code": "2fa"}, headers=auth(w.a)
    )
    assert (r.status_code, r.json()["code"]) == (400, "PASSWORD_REQUIRED")
    r = await w.c.post(
        "/api/v1/accounts/login/complete", json={"login_id": "login-1", "password": "pw"}, headers=auth(w.a)
    )
    assert r.status_code == 201 and r.json()["id"] == w.a1.id
    assert calls["complete"] == ("login-1", None, "pw", w.a.id)  # the login belongs to the caller


async def test_login_input_checks_and_throttle(world, monkeypatch):
    w = world

    async def fake_start(*args):
        return "x"

    monkeypatch.setattr(acc, "start_login", fake_start)
    bad = await w.c.post("/api/v1/accounts/login/start", json={"phone": "abc"}, headers=auth(w.a))
    assert (bad.status_code, bad.json()["code"]) == (422, "INVALID_PHONE")
    half = await w.c.post(
        "/api/v1/accounts/login/start", json={"phone": "+380501112233", "api_id": 5}, headers=auth(w.a)
    )
    assert half.json()["code"] == "API_CREDENTIALS_INCOMPLETE"
    for _ in range(10):
        assert (
            await w.c.post("/api/v1/accounts/login/start", json={"phone": "+380501112233"}, headers=auth(w.a))
        ).status_code == 200
    r = await w.c.post("/api/v1/accounts/login/start", json={"phone": "+380501112233"}, headers=auth(w.a))
    assert (r.status_code, r.json()["code"]) == (429, "TOO_MANY_ATTEMPTS")


async def test_complete_login_of_another_user_is_expired():
    """A login started by one user cannot be finished by another, even with the id."""

    class Store:
        async def get(self, login_id):
            from app.services.telegram.login_store import PendingLogin

            return PendingLogin(user_id=1, phone="+1", phone_code_hash="h", session="s")

    with pytest.raises(AccountError, match="expired"):
        await acc.complete_login(None, Store(), "id", code="1", expected_user_id=2)


# --- bulk import: collecting files ---


def names(collected):
    return [(c.filename, c.json is not None) for c in collected.candidates], [
        (r.filename, r.code) for r in collected.rejected
    ]


def test_pairs_session_with_json_by_name():
    got = import_service.collect(
        [
            Upload("a.session", b"1"),
            Upload("A.JSON", b"{}"),
            Upload("b.session", b"2"),
            Upload("c.json", b"{}"),
            Upload("notes.txt", b"x"),
        ]
    )
    assert names(got) == (
        [("a.session", True), ("b.session", False)],
        [("notes.txt", "UNSUPPORTED_FILE"), ("c.json", "ORPHAN_JSON")],
    )


def test_zip_pairs_per_folder_and_ignores_junk():
    archive = make_zip(
        {
            "one/acc.session": b"1",
            "one/acc.json": b"{}",
            "two/acc.session": b"2",  # same name, other folder: no json
            "__MACOSX/one/._acc.session": b"junk",
            "readme.txt": b"hi",
            "../../evil.session": b"3",  # only the file name is used
        }
    )
    got = import_service.collect([Upload("pack.zip", archive)])
    assert names(got) == ([("acc.session", True), ("acc.session", False), ("evil.session", False)], [])


def test_broken_and_oversized_archives():
    with pytest.raises(ImportBatchError) as exc:
        import_service.collect([Upload("x.zip", b"not a zip")])
    assert exc.value.code == "BAD_ZIP"
    big = make_zip({"a.session": b"x" * (import_service.MAX_FILE_BYTES + 1)})
    with pytest.raises(ImportBatchError) as exc:
        import_service.collect([Upload("big.zip", big)])
    assert exc.value.code == "ZIP_TOO_BIG"
    got = import_service.collect([Upload("huge.session", b"x" * (import_service.MAX_FILE_BYTES + 1))])
    assert names(got) == ([], [("huge.session", "FILE_TOO_BIG")])


# --- bulk import: API and worker ---


def form(files: list[tuple[str, bytes]], options: dict | None = None):
    data = {"options": json.dumps(options)} if options else {}
    return {"files": [("files", (name, content)) for name, content in files], "data": data}


async def post_import(w, files, options=None):
    parts = form(files, options)
    return await w.c.post("/api/v1/accounts/imports", files=parts["files"], data=parts["data"], headers=auth(w.a))


async def test_import_creates_items_and_queues_the_good_ones(world, tmp_path):
    w = world
    good, good2 = make_session(tmp_path, "g1"), make_session(tmp_path, "g2")
    r = await post_import(
        w,
        [
            ("g1.session", good),
            ("g1.json", json.dumps({"app_id": 1, "app_hash": "h" * 32}).encode()),
            ("g2.session", good2),
            ("broken.session", b"not sqlite"),
            ("lonely.json", b"{}"),
            ("notes.txt", b"x"),
        ],
        {"api_id": 111, "api_hash": "0123456789abcdef", "proxy": {"type": "socks5", "host": "1.2.3.4", "port": 1}},
    )
    assert r.status_code == 201
    body = r.json()
    by_name = {i["filename"]: i for i in body["items"]}
    assert by_name["g1.session"]["has_json"] is True and by_name["g2.session"]["has_json"] is False
    assert (body["total"], body["pending"], body["failed"], body["finished"]) == (5, 2, 3, False)
    assert by_name["broken.session"]["error_code"] == "INVALID_SESSION_FILE"
    assert (
        by_name["lonely.json"]["error_code"] == "ORPHAN_JSON"
        and by_name["notes.txt"]["error_code"] == "UNSUPPORTED_FILE"
    )
    queued = sorted(args[0] for fn, args, _ in w.pool.jobs if fn == "account_import")
    assert queued == sorted([by_name["g1.session"]["id"], by_name["g2.session"]["id"]])

    # nothing readable is stored: the session is encrypted, secrets of the batch too
    row = await w.db.get(AccountImportItem, by_name["g2.session"]["id"])
    assert row.session_enc and "SQLite" not in row.session_enc and crypto.decrypt(row.session_enc)
    assert "0123456789abcdef" not in r.text


async def test_import_progress_and_isolation(world, tmp_path):
    w = world
    batch_id = (await post_import(w, [("a.session", make_session(tmp_path))])).json()["id"]
    got = await w.c.get(f"/api/v1/accounts/imports/{batch_id}", headers=auth(w.a))
    assert got.status_code == 200 and got.json()["pending"] == 1
    foreign = await w.c.get(f"/api/v1/accounts/imports/{batch_id}", headers=auth(w.b))
    assert foreign.status_code == 404
    listed = await w.c.get("/api/v1/accounts/imports", headers=auth(w.a))
    assert [b["id"] for b in listed.json()] == [batch_id]
    assert (await w.c.get("/api/v1/accounts/imports", headers=auth(w.b))).json() == []


async def test_import_input_errors(world, tmp_path):
    w = world
    r = await w.c.post("/api/v1/accounts/imports", files=[("other", ("x", b"1"))], headers=auth(w.a))
    assert r.status_code == 422
    r = await post_import(w, [("x.zip", b"nope")])
    assert (r.status_code, r.json()["code"]) == (422, "BAD_ZIP")
    r = await post_import(w, [("a.session", make_session(tmp_path))], {"api_id": 5})
    assert r.json()["code"] == "API_CREDENTIALS_INCOMPLETE"
    parts = form([("a.session", make_session(tmp_path))])
    r = await w.c.post(
        "/api/v1/accounts/imports", files=parts["files"], data={"options": "{not json"}, headers=auth(w.a)
    )
    assert r.json()["code"] == "INVALID_IMPORT_OPTIONS"
    assert (await w.c.post("/api/v1/accounts/imports", files=[], headers=auth(w.a))).status_code == 422


async def test_import_from_zip_and_unreachable_queue(world, tmp_path):
    w = world
    archive = make_zip(
        {"x/a.session": make_session(tmp_path, "a"), "x/a.json": b"{}", "x/b.session": make_session(tmp_path, "b")}
    )
    body = (await post_import(w, [("pack.zip", archive)])).json()
    assert [(i["filename"], i["has_json"]) for i in body["items"]] == [("a.session", True), ("b.session", False)]
    w.pool.fail = True
    r = await post_import(w, [("c.session", make_session(tmp_path, "c"))])
    assert (r.status_code, r.json()["code"]) == (503, "QUEUE_UNAVAILABLE")
    # the batch is saved anyway: the worker's tick picks stale pending items up
    stale = await import_service.stale_pending_ids(w.db, datetime.now(UTC) + timedelta(minutes=5))
    assert len(stale) == 3


async def test_worker_connects_items_and_erases_sessions(world, tmp_path, monkeypatch):
    w = world
    body = (
        await post_import(
            w,
            [
                ("ok.session", make_session(tmp_path, "ok")),
                ("dead.session", make_session(tmp_path, "d")),
                ("boom.session", make_session(tmp_path, "b")),
            ],
        )
    ).json()
    ids = {i["filename"]: i["id"] for i in body["items"]}
    seen = {}

    async def fake_connect(db, user_id, session, api_id, api_hash, proxy, json_data):
        seen["args"] = (user_id, api_id, json_data)
        if seen.get("n") == 1:
            raise AccountError("Session is dead: AuthKeyUnregisteredError")
        if seen.get("n") == 2:
            raise TimeoutError("network")
        return w.a1

    monkeypatch.setattr(acc, "connect_string_session", fake_connect)
    results = []
    for n, name in enumerate(["ok.session", "dead.session", "boom.session"]):
        seen["n"] = n
        results.append(await import_service.run_item(w.db, ids[name]))
    assert results == ["done", "failed", "failed"]

    items = {
        i["filename"]: i
        for i in (await w.c.get(f"/api/v1/accounts/imports/{body['id']}", headers=auth(w.a))).json()["items"]
    }
    assert items["ok.session"]["account_id"] == w.a1.id and items["ok.session"]["status"] == "done"
    assert items["dead.session"]["error_code"] == "ACCOUNT_ERROR" and "dead" in items["dead.session"]["error_text"]
    assert items["boom.session"]["error_code"] == "IMPORT_FAILED"
    rows = list(await w.db.scalars(select(AccountImportItem)))
    assert all(r.session_enc is None and r.json_enc is None for r in rows)  # erased after processing
    assert (await w.c.get(f"/api/v1/accounts/imports/{body['id']}", headers=auth(w.a))).json()["finished"] is True
    assert await import_service.run_item(w.db, ids["ok.session"]) == "noop"  # a repeated job does nothing


async def test_worker_passes_batch_options_and_json(world, tmp_path, monkeypatch):
    w = world
    meta = json.dumps({"app_id": 9}).encode()
    body = (
        await post_import(
            w,
            [("a.session", make_session(tmp_path)), ("a.json", meta)],
            {"api_id": 42, "api_hash": "0123456789abcdef", "proxy": {"type": "http", "host": "5.6.7.8", "port": 8080}},
        )
    ).json()
    got = {}

    async def fake_connect(db, user_id, session, api_id, api_hash, proxy, json_data):
        got.update(user_id=user_id, api_id=api_id, api_hash=api_hash, proxy=proxy, json=json_data)
        return w.a1

    monkeypatch.setattr(acc, "connect_string_session", fake_connect)
    await import_service.run_item(w.db, body["items"][0]["id"])
    assert got["user_id"] == w.a.id and got["api_id"] == 42 and got["api_hash"] == "0123456789abcdef"
    assert got["proxy"].host == "5.6.7.8" and got["json"] == meta


async def test_stale_pending_items_are_found(world, tmp_path):
    w = world
    await post_import(w, [("a.session", make_session(tmp_path))])
    assert await import_service.stale_pending_ids(w.db) == []  # just created: the queue has it
    assert len(await import_service.stale_pending_ids(w.db, datetime.now(UTC) + timedelta(minutes=2))) == 1
    row = await w.db.scalar(select(AccountImportItem))
    row.status = ImportItemStatus.DONE
    await w.db.commit()
    assert await import_service.stale_pending_ids(w.db, datetime.now(UTC) + timedelta(minutes=2)) == []
