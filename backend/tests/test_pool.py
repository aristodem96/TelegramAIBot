"""ClientPool tests against the local Redis (docker compose). Skipped when Redis is not reachable."""

import asyncio
import time

import pytest
from redis.asyncio import Redis

from app.models import TgAccount
from app.services.telegram import pool as pool_mod
from app.services.telegram.activity import ActivityOptions
from app.services.telegram.pool import AccountBusy, ClientPool

REDIS_URL = "redis://localhost:6379/15"


def age(pool: ClientPool, account_id: int, seconds: float) -> None:
    """Pretend the account's client has not been used for `seconds` more."""
    pool._entries[account_id].last_used -= seconds


class FakeClient:
    def __init__(self, connect_error: Exception | None = None) -> None:
        self.connected = False
        self.connects = 0
        self.connect_error = connect_error

    async def connect(self) -> None:
        if self.connect_error is not None:
            raise self.connect_error
        self.connected = True
        self.connects += 1

    async def disconnect(self) -> None:
        self.connected = False

    def is_connected(self) -> bool:
        return self.connected


@pytest.fixture
async def redis():
    client = Redis.from_url(REDIS_URL)
    try:
        await client.ping()
    except Exception:
        pytest.skip("Redis is not running")
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


def make_pool(redis: Redis, worker: str, interval: float = 0.0) -> tuple[ClientPool, list[FakeClient]]:
    created: list[FakeClient] = []

    def factory(account: TgAccount) -> FakeClient:
        created.append(FakeClient())
        return created[-1]

    return ClientPool(redis, worker, factory, min_send_interval=interval), created  # type: ignore[arg-type]


async def test_reuses_one_connection_per_account(redis: Redis) -> None:
    pool, created = make_pool(redis, "w1")
    acc = TgAccount(id=1)
    async with pool.client(acc):
        pass
    async with pool.client(acc):
        pass
    assert len(created) == 1 and created[0].connects == 1
    await pool.close()
    assert not created[0].connected


async def test_second_worker_cannot_take_owned_account(redis: Redis) -> None:
    p1, _ = make_pool(redis, "w1")
    p2, _ = make_pool(redis, "w2")
    acc = TgAccount(id=7)
    async with p1.client(acc):
        pass
    with pytest.raises(AccountBusy):
        async with p2.client(acc):
            pass
    await p1.close()  # releases ownership
    async with p2.client(acc):
        pass
    await p2.close()


async def test_send_interval_per_account_and_parallel_accounts(redis: Redis) -> None:
    pool, _ = make_pool(redis, "w1", interval=0.3)
    a, b = TgAccount(id=1), TgAccount(id=2)

    async def send(acc: TgAccount) -> float:
        async with pool.client(acc, send=True):
            return time.monotonic()

    start = time.monotonic()
    t_a1, t_b1 = await asyncio.gather(send(a), send(b))
    t_a2 = await send(a)
    assert t_a1 - start < 0.1 and t_b1 - start < 0.1  # different accounts are not throttled by each other
    assert t_a2 - t_a1 >= 0.29  # same account waits for its interval
    await pool.close()


async def test_idle_clients_are_reaped(redis: Redis, monkeypatch: pytest.MonkeyPatch) -> None:
    pool, created = make_pool(redis, "w1")
    async with pool.client(TgAccount(id=3)):
        pass
    age(pool, 3, 601)  # unused for 10 min + 1 s
    await pool.renew_and_reap()
    assert pool.connected_accounts == [] and not created[0].connected
    assert await redis.get("tg:account_owner:3") is None


async def test_keep_alive_accounts_stay_connected_longer(redis: Redis, monkeypatch: pytest.MonkeyPatch) -> None:
    pool, created = make_pool(redis, "w1")
    async with pool.client(TgAccount(id=4), keep_alive=True):  # e.g. a campaign send
        pass
    async with pool.client(TgAccount(id=5)):  # e.g. a one-off sync
        pass
    age(pool, 4, 3600)
    age(pool, 5, 3600)  # an hour without use
    await pool.renew_and_reap()
    assert pool.connected_accounts == [4]  # the working account keeps its connection (2 h)
    age(pool, 4, 3600 + 5)  # 2 h + 5 s without use
    await pool.renew_and_reap()
    assert pool.connected_accounts == []
    await pool.close()


OPTIONS = ActivityOptions()


def make_hook_pool(redis: Redis, hook, interval: float = 0.3) -> ClientPool:
    return ClientPool(redis, "w1", lambda account: FakeClient(), min_send_interval=interval, idle_hook=hook)  # type: ignore[arg-type]


async def send_twice(pool: ClientPool, acc: TgAccount, activity: ActivityOptions | None = OPTIONS) -> float:
    async with pool.client(acc, send=True, activity=activity):
        pass
    first = time.monotonic()
    async with pool.client(acc, send=True, activity=activity):
        pass
    return time.monotonic() - first


async def test_idle_hook_fills_the_pause(redis: Redis, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pool_mod.get_settings(), "activity_min_budget", 0.1)
    calls: list[tuple[int, float]] = []

    async def hook(client, account, budget, options):
        calls.append((account.id, budget))
        await asyncio.sleep(0.05)  # finishes early: the rest of the pause is slept

    pool = make_hook_pool(redis, hook)
    elapsed = await send_twice(pool, TgAccount(id=1))
    assert len(calls) == 1 and calls[0][0] == 1 and 0.25 < calls[0][1] <= 0.3  # not called before the first send
    assert 0.29 <= elapsed < 0.4
    await pool.close()


async def test_idle_hook_errors_and_overruns_do_not_delay_send(redis: Redis, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pool_mod.get_settings(), "activity_min_budget", 0.1)

    async def failing(client, account, budget, options):
        raise RuntimeError("boom")

    async def slow(client, account, budget, options):
        await asyncio.sleep(5)

    for hook in (failing, slow):
        pool = make_hook_pool(redis, hook)
        elapsed = await send_twice(pool, TgAccount(id=2))
        assert 0.29 <= elapsed < 0.4  # send happens on time, hook cancelled at the budget
        await pool.close()


async def test_idle_hook_only_when_enabled(redis: Redis, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = pool_mod.get_settings()
    monkeypatch.setattr(settings, "activity_min_budget", 0.1)
    calls: list[float] = []

    async def hook(client, account, budget, options):
        calls.append(budget)

    pool = make_hook_pool(redis, hook)
    await send_twice(pool, TgAccount(id=3), activity=None)  # campaign without activity
    monkeypatch.setattr(settings, "activity_enabled", False)
    await send_twice(pool, TgAccount(id=4))  # global switch off
    monkeypatch.setattr(settings, "activity_enabled", True)
    monkeypatch.setattr(settings, "activity_min_budget", 1.0)
    await send_twice(pool, TgAccount(id=5))  # pause too short
    assert calls == []
    await pool.close()


async def test_campaign_interval_overrides_default(redis: Redis) -> None:
    pool, _ = make_pool(redis, "w1", interval=0.0)
    acc = TgAccount(id=6)
    async with pool.client(acc, send=True, interval=0.3):
        pass
    first = time.monotonic()
    async with pool.client(acc, send=True, interval=0.3):
        pass
    assert time.monotonic() - first >= 0.29
    await pool.close()


# ---- urgent uses: the owner's tasks (ADR-036) ----


async def test_urgent_goes_ahead_of_waiting_uses(redis: Redis) -> None:
    pool, _ = make_pool(redis, "w1")
    acc = TgAccount(id=20)
    order: list[str] = []
    release = asyncio.Event()

    async def use(name: str, urgent: bool = False, hold: asyncio.Event | None = None) -> None:
        async with pool.client(acc, urgent=urgent):
            order.append(name)
            if hold:
                await hold.wait()

    first = asyncio.create_task(use("running", hold=release))
    await asyncio.sleep(0.02)
    waiting = asyncio.create_task(use("regular"))
    await asyncio.sleep(0.02)
    urgent = asyncio.create_task(use("urgent", urgent=True))
    await asyncio.sleep(0.02)
    assert order == ["running"]  # an action already running is not interrupted
    release.set()
    await asyncio.gather(first, waiting, urgent)
    assert order == ["running", "urgent", "regular"]
    await pool.close()


async def test_urgent_interrupts_the_pause_and_keeps_the_schedule(redis: Redis) -> None:
    pool, _ = make_pool(redis, "w1", interval=0.05)
    acc = TgAccount(id=21)
    sent: dict[str, float] = {}

    async def send(name: str, interval: float | None = None, urgent: bool = False) -> None:
        async with pool.client(acc, send=True, interval=interval, urgent=urgent):
            sent[name] = time.monotonic()

    await send("first", interval=0.6)
    start = time.monotonic()
    campaign = asyncio.create_task(send("campaign", interval=0.6))  # waits 0.6 s before its send
    await asyncio.sleep(0.1)
    await send("urgent", urgent=True)  # does not wait for the campaign's pause
    await campaign
    assert sent["urgent"] - start < 0.2
    assert 0.55 <= sent["campaign"] - start < 0.75  # the campaign kept its original time
    await pool.close()


async def test_urgent_cancels_idle_activity(redis: Redis, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pool_mod.get_settings(), "activity_min_budget", 0.1)
    cancelled = asyncio.Event()

    async def hook(client, account, budget, options):
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    pool = make_hook_pool(redis, hook, interval=0.01)
    acc = TgAccount(id=22)
    async with pool.client(acc, send=True, interval=0.5, activity=OPTIONS):
        pass
    campaign = asyncio.create_task(_send(pool, acc, interval=0.5, activity=OPTIONS))
    await asyncio.sleep(0.05)
    start = time.monotonic()
    async with pool.client(acc, send=True, urgent=True):
        urgent_at = time.monotonic()
    await campaign
    assert cancelled.is_set() and urgent_at - start < 0.1
    await pool.close()


async def test_cancelled_urgent_does_not_block_others(redis: Redis) -> None:
    pool, _ = make_pool(redis, "w1")
    acc = TgAccount(id=23)
    release = asyncio.Event()

    async def hold() -> None:
        async with pool.client(acc):
            await release.wait()

    holder = asyncio.create_task(hold())
    await asyncio.sleep(0.01)
    urgent = asyncio.create_task(_send(pool, acc, urgent=True))
    regular = asyncio.create_task(_send(pool, acc))
    await asyncio.sleep(0.01)
    urgent.cancel()
    release.set()
    await asyncio.wait_for(asyncio.gather(holder, regular), 1)
    await pool.close()


async def _send(pool: ClientPool, acc: TgAccount, **kwargs) -> None:
    async with pool.client(acc, send=True, **kwargs):
        pass


# ---- a session Telegram refuses on connecting ----


async def test_a_refused_session_is_reported_and_released(redis: Redis) -> None:
    from telethon import errors as tg_errors

    dead: list[tuple[int, str]] = []

    class RefusedClient(FakeClient):
        async def connect(self) -> None:
            raise tg_errors.AuthKeyDuplicatedError(None)

    async def hook(account_id: int, exc: BaseException) -> None:
        dead.append((account_id, type(exc).__name__))

    pool = ClientPool(redis, "w1", lambda account: RefusedClient(), min_send_interval=0, dead_hook=hook)  # type: ignore[arg-type]
    with pytest.raises(tg_errors.AuthKeyDuplicatedError):
        async with pool.client(TgAccount(id=30)):
            pass
    assert dead == [(30, "AuthKeyDuplicatedError")]
    assert not await redis.exists("tg:account_owner:30")  # another worker may try (and see it dead) at once

    class Offline(FakeClient):
        async def connect(self) -> None:
            raise ConnectionError("no network")

    pool = ClientPool(redis, "w1", lambda account: Offline(), min_send_interval=0, dead_hook=hook)  # type: ignore[arg-type]
    with pytest.raises(ConnectionError):
        async with pool.client(TgAccount(id=31)):
            pass
    assert len(dead) == 1  # a network error says nothing about the session


# ---- a dropped connection is healed on next use (prod incident 2026-11-14) ----


async def test_dropped_connection_is_reconnected_on_next_use(redis: Redis) -> None:
    pool, created = make_pool(redis, "w1")
    acc = TgAccount(id=40)
    async with pool.client(acc):
        pass
    client = created[0]
    assert client.connects == 1
    client.connected = False  # the connection dropped and Telethon stopped retrying
    async with pool.client(acc) as c:
        assert c.is_connected()  # the pool reconnected instead of handing out a disconnected client
    assert len(created) == 1 and client.connects == 2  # same client, reconnected
    await pool.close()


async def test_reaper_drops_a_disconnected_idle_client(redis: Redis) -> None:
    pool, created = make_pool(redis, "w1")
    acc = TgAccount(id=41)
    async with pool.client(acc):
        pass
    created[0].connected = False  # dropped while idle
    await pool.renew_and_reap()
    assert acc.id not in pool.connected_accounts  # reopened cleanly on next use, ownership freed
    assert not await redis.exists("tg:account_owner:41")
    await pool.close()


async def test_a_session_that_dies_while_disconnected_is_reported_on_reconnect(redis: Redis) -> None:
    from telethon import errors as tg_errors

    dead: list[tuple[int, str]] = []

    async def hook(account_id: int, exc: BaseException) -> None:
        dead.append((account_id, type(exc).__name__))

    created: list[FakeClient] = []

    def factory(account: TgAccount) -> FakeClient:
        created.append(FakeClient())
        return created[-1]

    pool = ClientPool(redis, "w1", factory, min_send_interval=0, dead_hook=hook)  # type: ignore[arg-type]
    acc = TgAccount(id=42)
    async with pool.client(acc):
        pass
    created[0].connected = False
    created[0].connect_error = tg_errors.SessionRevokedError(None)  # revoked while we were disconnected
    with pytest.raises(tg_errors.SessionRevokedError):
        async with pool.client(acc):
            pass
    assert dead == [(42, "SessionRevokedError")]
    assert acc.id not in pool.connected_accounts
    assert not await redis.exists("tg:account_owner:42")
    await pool.close()


# ---- no connection to Telegram (prod 2026-11-26: a dead proxy, every command failed silently) ----


class SlowClient(FakeClient):
    """Telethon retrying a connection through a dead proxy: takes a while, then fails (or succeeds)."""

    def __init__(self, delay: float, error: Exception | None = None) -> None:
        super().__init__(error)
        self.delay = delay

    async def connect(self) -> None:
        await asyncio.sleep(self.delay)
        await super().connect()


async def test_a_long_failed_connect_is_reported_as_no_connection(
    redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pool_mod, "OWNER_TTL", 0.3)  # the connect takes longer than the ownership lives
    marks: list[tuple[int, str | None]] = []

    async def hook(account_id: int, exc: BaseException | None) -> None:
        marks.append((account_id, type(exc).__name__ if exc else None))

    client = SlowClient(0.7, ConnectionError("Connection to Telegram failed 5 time(s)"))
    pool = ClientPool(redis, "w1", lambda account: client, min_send_interval=0, unreachable_hook=hook)  # type: ignore[arg-type]
    with pytest.raises(pool_mod.AccountUnreachable) as caught:
        async with pool.client(TgAccount(id=50)):
            pass
    assert str(caught.value) == "NO_CONNECTION"  # what the panel shows, not LockNotOwnedError
    assert marks == [(50, "ConnectionError")]
    assert not await redis.exists("tg:account_owner:50")


async def test_ownership_lives_through_a_long_connect(redis: Redis, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pool_mod, "OWNER_TTL", 0.3)
    pool = ClientPool(redis, "w1", lambda account: SlowClient(0.7), min_send_interval=0)  # type: ignore[arg-type]
    async with pool.client(TgAccount(id=51)):
        assert await redis.exists("tg:account_owner:51")  # no other worker could take it meanwhile
    await pool.close()


async def test_a_slow_account_does_not_hold_up_others(redis: Redis) -> None:
    pool = ClientPool(redis, "w1", lambda account: SlowClient(1.0 if account.id == 52 else 0.0), min_send_interval=0)  # type: ignore[arg-type]

    async def use(account_id: int) -> float:
        async with pool.client(TgAccount(id=account_id)):
            return time.monotonic()

    start = time.monotonic()
    slow = asyncio.create_task(use(52))
    await asyncio.sleep(0.05)
    fast_done = await use(53)
    assert fast_done - start < 0.5  # did not wait for account 52's connect
    await slow
    await pool.close()


async def test_the_mark_goes_when_a_connection_works_again(redis: Redis) -> None:
    marks: list[tuple[int, str | None]] = []

    async def hook(account_id: int, exc: BaseException | None) -> None:
        marks.append((account_id, type(exc).__name__ if exc else None))

    pool = ClientPool(redis, "w1", lambda account: FakeClient(), min_send_interval=0, unreachable_hook=hook)  # type: ignore[arg-type]
    async with pool.client(TgAccount(id=54, last_error="NO_CONNECTION")):
        pass
    async with pool.client(TgAccount(id=55, last_error="FLOOD_WAIT")):
        pass
    assert marks == [(54, None)]  # only a marked account is touched
    await pool.close()


# ---- a frozen account (ADR-065) ----


async def test_a_freeze_is_reported_once_in_the_background(redis: Redis) -> None:
    from telethon import errors as tg_errors

    reported: list[tuple[int, str]] = []
    release = asyncio.Event()

    async def hook(account_id: int, exc: BaseException, request: str) -> None:
        await release.wait()  # a slow database must not hold up the request that saw the freeze
        reported.append((account_id, request))

    class Frozen(FakeClient):
        on_frozen = None

    pool = ClientPool(redis, "w1", lambda account: Frozen(), min_send_interval=0, frozen_hook=hook)  # type: ignore[arg-type]
    async with pool.client(TgAccount(id=60)) as client:
        exc = tg_errors.FrozenMethodInvalidError(request=None)
        client.on_frozen(exc, "SendMessageRequest")  # returns at once
        client.on_frozen(exc, "JoinChannelRequest")  # the same freeze again within a minute: not reported twice
    assert reported == []
    release.set()
    await pool.close()  # a report under way is finished, not lost
    assert reported == [(60, "SendMessageRequest")]


# ---- a Redis failure ----


async def test_the_heartbeat_survives_a_redis_failure(redis: Redis, monkeypatch: pytest.MonkeyPatch) -> None:
    """One failed beat (Redis restarting) used to end the beat for good: idle connections stayed open, ownership was
    never renewed again."""
    from redis.exceptions import ConnectionError as RedisConnectionError

    monkeypatch.setattr(pool_mod, "OWNER_TTL", 0.3)  # a beat every 0.1 s
    pool, created = make_pool(redis, "w1")
    pool.start()
    async with pool.client(TgAccount(id=61)):
        pass
    lock = pool._entries[61].owner_lock
    real, calls = lock.reacquire, []

    async def flaky() -> bool:
        calls.append(1)
        if len(calls) == 1:
            raise RedisConnectionError("Redis is restarting")
        return await real()

    monkeypatch.setattr(lock, "reacquire", flaky)
    await asyncio.sleep(0.35)
    assert len(calls) >= 2 and pool._heartbeat is not None and not pool._heartbeat.done()  # it goes on
    assert await redis.exists("tg:account_owner:61")  # and keeps the ownership
    age(pool, 61, 601)
    await asyncio.sleep(0.25)
    assert pool.connected_accounts == [] and not created[0].connected  # idle connections are still closed
    await pool.close()
