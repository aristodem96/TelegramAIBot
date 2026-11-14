"""The monitor (ADR-029): checks and the alerts that follow their changes."""

import os
import time
from datetime import UTC, datetime, timedelta

import httpx
from pydantic import SecretStr

from app.core.config import get_settings
from app.models import Chat, Post, Publication, TgAccount, User
from app.models.enums import ChatType, PublicationStatus
from app.services import monitor
from app.services.monitor import Result


class FakeRedis:
    def __init__(self, alive=True, queue=0, broken=False):
        self.alive, self.queue, self.broken = alive, queue, broken
        self.hashes: dict[str, dict[str, str]] = {}

    async def exists(self, key):
        if self.broken:
            raise ConnectionError("down")
        return 1 if self.alive else 0

    async def zcard(self, key):
        if self.broken:
            raise ConnectionError("down")
        return self.queue

    async def hget(self, name, key):
        return self.hashes.get(name, {}).get(key)

    async def hset(self, name, key, value):
        self.hashes.setdefault(name, {})[key] = value

    async def hdel(self, name, key):
        self.hashes.get(name, {}).pop(key, None)


def client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ---- checks ----


async def test_api_check():
    ok = await monitor.check_api(client(lambda r: httpx.Response(200, json={"status": "ok"})))
    assert ok.ok
    bad = await monitor.check_api(client(lambda r: httpx.Response(503)))
    assert not bad.ok and "503" in bad.detail

    def boom(request):
        raise httpx.ConnectError("refused")

    down = await monitor.check_api(client(boom))
    assert not down.ok and "unreachable" in down.detail


async def test_worker_and_queue_checks():
    assert [r.ok for r in await monitor.check_worker(FakeRedis(alive=True))] == [True, True]
    results = await monitor.check_worker(FakeRedis(alive=False))
    assert [(r.name, r.ok) for r in results] == [("redis", True), ("worker", False)]
    broken = await monitor.check_worker(FakeRedis(broken=True))
    assert [(r.name, r.ok) for r in broken] == [("redis", False)]  # not reported as a dead worker too

    assert (await monitor.check_queue(FakeRedis(queue=10))).ok
    big = await monitor.check_queue(FakeRedis(queue=get_settings().monitor_queue_max + 1))
    assert not big.ok and "tasks wait" in big.detail
    assert (await monitor.check_queue(FakeRedis(broken=True))).ok  # Redis trouble is the worker check's business


def test_backup_check(tmp_path, monkeypatch):
    settings = get_settings()
    marker = tmp_path / "last_success"
    monkeypatch.setattr(settings, "monitor_backup_marker", str(marker))
    assert monitor.check_backup().detail == "there is no successful backup yet"
    marker.write_text("ok")
    assert monitor.check_backup().ok
    old = time.time() - 40 * 3600
    os.utime(marker, (old, old))
    stale = monitor.check_backup()
    assert not stale.ok and "40 hours" in stale.detail
    monkeypatch.setattr(settings, "monitor_backup_marker", str(tmp_path / "missing-dir" / "last_success"))
    assert monitor.check_backup().ok  # no backup volume here: nothing to watch


def test_disk_check(monkeypatch):
    from collections import namedtuple

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(monitor.shutil, "disk_usage", lambda path: usage(100, 95, 5))
    full = monitor.check_disk()
    assert not full.ok and "95%" in full.detail
    monkeypatch.setattr(monitor.shutil, "disk_usage", lambda path: usage(100, 40, 60))
    assert monitor.check_disk().ok


async def test_overdue_check(db, monkeypatch):
    import app.services.monitor as module

    class Factory:  # the monitor opens its own session: give it the test one
        def __call__(self):
            return self

        async def __aenter__(self):
            return db

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(module, "SessionFactory", Factory())
    user = User(email="m@x.io")
    db.add(user)
    await db.flush()
    account = TgAccount(user_id=user.id, tg_user_id=1, session_enc="x")
    chat = Chat(tg_chat_id=-1001, type=ChatType.SUPERGROUP, title="G")
    post = Post(user_id=user.id, text="x")
    db.add_all([account, chat, post])
    await db.flush()
    now = datetime.now(UTC)
    limit = get_settings().monitor_overdue_max
    for _ in range(limit):
        db.add(Publication(user_id=user.id, account_id=account.id, chat_id=chat.id, post_id=post.id,
                           status=PublicationStatus.PENDING, scheduled_at=now - timedelta(minutes=30)))  # fmt: skip
    await db.commit()
    results = await monitor.check_overdue(now)
    assert [(r.name, r.ok) for r in results] == [("database", True), ("overdue", False)]
    assert f"{limit} sends" in results[1].detail
    assert (await monitor.check_overdue(now - timedelta(hours=2)))[1].ok  # nothing was planned that long ago


# ---- alerts ----


async def test_alert_lifecycle():
    redis = FakeRedis()
    ok, bad = Result("worker", True), Result("worker", False, "silent")
    t0 = 1_000_000.0
    assert await monitor.alerts_for(redis, [ok], t0) == []
    assert await monitor.alerts_for(redis, [bad], t0) == ["🔴 Worker: silent"]  # began to fail
    assert await monitor.alerts_for(redis, [bad], t0 + 60) == []  # not repeated at once
    repeat = get_settings().monitor_repeat_hours * 3600
    again = await monitor.alerts_for(redis, [bad], t0 + repeat + 1)
    assert len(again) == 1 and "still failing" in again[0] and "6 h" in again[0]
    assert await monitor.alerts_for(redis, [bad], t0 + repeat + 120) == []
    assert await monitor.alerts_for(redis, [ok], t0 + repeat + 180) == ["🟢 Worker is back to normal"]
    assert await monitor.alerts_for(redis, [ok], t0 + repeat + 240) == []  # recovered once only
    assert redis.hashes["monitor:alerts"] == {}


async def test_each_check_has_its_own_alert():
    redis = FakeRedis()
    texts = await monitor.alerts_for(
        redis, [Result("api", False, "down"), Result("disk", False, "full"), Result("queue", True)], 5.0
    )
    assert texts == ["🔴 API: down", "🔴 Disk: full"]


# ---- sending ----


async def test_alerts_go_to_telegram(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "alert_bot_token", SecretStr("123:SECRET"))
    monkeypatch.setattr(settings, "alert_chat_id", "42")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.content))
        return httpx.Response(200, json={"ok": True})

    http = client(handler)
    send = monitor.telegram_sender(http)
    assert send is not None
    await send("🔴 API: down")
    assert seen[0][0] == "https://api.telegram.org/bot123:SECRET/sendMessage"
    assert b'"chat_id":"42"' in seen[0][1].replace(b" ", b"") and b"API: down" in seen[0][1]


async def test_a_failed_delivery_does_not_log_the_token(monkeypatch, caplog):
    settings = get_settings()
    monkeypatch.setattr(settings, "alert_bot_token", SecretStr("123:SECRET"))
    monkeypatch.setattr(settings, "alert_chat_id", "42")

    def boom(request):
        raise httpx.ConnectError("refused for https://api.telegram.org/bot123:SECRET/sendMessage")

    send = monitor.telegram_sender(client(boom))
    assert send is not None
    with caplog.at_level("WARNING", logger="monitor"):
        await send("x")
        bad = monitor.telegram_sender(client(lambda r: httpx.Response(401)))
        assert bad is not None
        await bad("x")
    assert "SECRET" not in caplog.text and "not delivered" in caplog.text


def test_no_bot_configured(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "alert_bot_token", None)
    assert monitor.telegram_sender(client(lambda r: httpx.Response(200))) is None


async def test_tick_sends_only_news(monkeypatch):
    redis = FakeRedis(alive=False)
    sent: list[str] = []

    async def send(text):
        sent.append(text)

    async def fine(*a, **k):
        return [Result("database", True), Result("overdue", True)]

    monkeypatch.setattr(monitor, "check_overdue", fine)
    monkeypatch.setattr(monitor, "check_backup", lambda: Result("backup", True))
    monkeypatch.setattr(monitor, "check_disk", lambda: Result("disk", True))

    async def calm(*a, **k):
        return [Result("capacity", True)]

    monkeypatch.setattr(monitor, "check_capacity", calm)
    monkeypatch.setattr(monitor.server_stats, "sample_if_due", calm)
    http = client(lambda r: httpx.Response(200))
    first = await monitor.tick(redis, http, send)
    assert first == ["🔴 Worker: the worker has not reported for a while"] and sent == first
    assert await monitor.tick(redis, http, send) == [] and len(sent) == 1
    redis.alive = True
    assert await monitor.tick(redis, http, send) == ["🟢 Worker is back to normal"]
