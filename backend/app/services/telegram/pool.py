"""Pool of connected Telethon clients for all accounts, shared by tasks in one worker process.

Guarantees:
- One live connection per account across ALL worker processes (Redis ownership lock with heartbeat),
  otherwise Telegram invalidates the session (AUTH_KEY_DUPLICATED).
- Inside a process, operations of one account run sequentially (`_Gate`); different accounts run in parallel.
- Urgent uses (the service owner's tasks, ADR-036) go ahead of everyone waiting for the account, and interrupt the pause
  a holder is waiting before its send (idle activity included): the holder steps aside, then waits out the rest of its
  original pause, so the user's schedule moves by seconds only. An action already running is never interrupted.
- Minimal interval between two sends of the same account (settings.tg_min_send_interval).
- The pause before a send can be filled by an idle hook (account activity, ADR-018) within a hard time budget;
  hook errors never affect the send.
- A session that Telegram refuses on connecting (revoked, AUTH_KEY_DUPLICATED…) is reported to `dead_hook`, so the
  account becomes `dead` whatever task tried to use it.
- A connection that cannot be made (dead proxy, no route to Telegram) raises `AccountUnreachable` (code NO_CONNECTION)
  and is reported to `unreachable_hook` (the account gets a visible mark); the next successful connection clears it.
  Ownership is kept alive while Telethon retries (it may take longer than OWNER_TTL), and one account still
  connecting never holds up the others.
- A request refused because Telegram froze the account (ADR-065) is reported to `frozen_hook` at once, in the
  background (the request itself is never held up), at most once a minute per account.
- Idle clients are disconnected and their ownership released: after TG_IDLE_TIMEOUT_MINUTES (10), or after
  TG_KEEP_ALIVE_MINUTES (120) for accounts used with keep_alive=True (campaign sends, interaction): one long-lived
  connection instead of reconnecting for every action.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field

from python_socks import ProxyError
from redis.asyncio import Redis
from redis.asyncio.lock import Lock
from redis.exceptions import LockError, RedisError
from telethon import TelegramClient

from app.core.config import get_settings
from app.models import TgAccount
from app.services.telegram.accounts import DEAD_SESSION_ERRORS, NO_CONNECTION
from app.services.telegram.activity import ActivityOptions
from app.services.telegram.client import client_for_account

log = logging.getLogger(__name__)

OWNER_TTL = 60  # seconds; renewed by heartbeat every OWNER_TTL / 3


# Fills the pause before a send: (connected client, account, budget seconds, campaign options).
# Must return within the budget (ActivityRunner).
IdleHook = Callable[[TelegramClient, TgAccount, float, ActivityOptions], Awaitable[object]]


# Called when Telegram refuses the session on connecting (revoked, duplicated…): the worker marks the account dead.
DeadHook = Callable[[int, BaseException], Awaitable[object]]


# Called with the error when no connection to Telegram could be made (proxy down…), and with None when a connection
# succeeds again for an account marked NO_CONNECTION: the worker sets / clears the account's mark.
UnreachableHook = Callable[[int, BaseException | None], Awaitable[object]]


# Called (in a background task) when a request of the account was refused because Telegram froze it (ADR-065):
# (account id, the error, the request's name).
FrozenHook = Callable[[int, BaseException, str], Awaitable[object]]
FROZEN_REPORT_GAP = 60.0  # seconds: one report per account in this time (every following request fails the same way)


class AccountBusy(Exception):
    """The account is connected by another worker process; retry the task later."""


class AccountUnreachable(ConnectionError):
    """No connection to Telegram could be made for the account (its proxy or the network); the session may be fine.
    `str()` is the code, so the panel shows a readable reason for the failed job."""

    def __init__(self, cause: BaseException) -> None:
        super().__init__(NO_CONNECTION)
        self.cause = cause


class _Gate:
    """Exclusive use of one account with priority: urgent acquirers go first; `preempt` is set while one waits."""

    def __init__(self) -> None:
        self._cond = asyncio.Condition()
        self._busy = False
        self._urgent = 0
        self.preempt = asyncio.Event()

    def locked(self) -> bool:
        return self._busy

    async def acquire(self, urgent: bool = False) -> None:
        async with self._cond:
            if urgent:
                self._urgent += 1
                self.preempt.set()
            try:
                await self._cond.wait_for(lambda: not self._busy and (urgent or self._urgent == 0))
            finally:
                if urgent:
                    self._urgent -= 1
                    if not self._urgent:
                        self.preempt.clear()
                        self._cond.notify_all()  # regular waiters may go now (also when this one was cancelled)
            self._busy = True

    async def release(self) -> None:
        async with self._cond:
            self._busy = False
            self._cond.notify_all()


@dataclass
class _Entry:
    client: TelegramClient
    owner_lock: Lock
    lock: _Gate = field(default_factory=_Gate)
    last_used: float = field(default_factory=time.monotonic)
    idle_timeout: float = 600.0  # seconds without use before the client is disconnected
    last_send: float = 0.0


class ClientPool:
    def __init__(
        self,
        redis: Redis,
        worker_id: str,
        client_factory: Callable[[TgAccount], TelegramClient] = client_for_account,
        min_send_interval: float | None = None,
        idle_hook: IdleHook | None = None,
        dead_hook: DeadHook | None = None,
        unreachable_hook: UnreachableHook | None = None,
        frozen_hook: FrozenHook | None = None,
    ) -> None:
        self._redis = redis
        self._worker_id = worker_id
        self._factory = client_factory
        self._min_interval = get_settings().tg_min_send_interval if min_send_interval is None else min_send_interval
        self._idle_hook = idle_hook
        self._dead_hook = dead_hook
        self._unreachable_hook = unreachable_hook
        self._frozen_hook = frozen_hook
        self._frozen_reported: dict[int, float] = {}
        self._background: set[asyncio.Task[None]] = set()
        self._entries: dict[int, _Entry] = {}
        self._open_locks: dict[int, asyncio.Lock] = {}  # per account: a slow connection never blocks other accounts
        self._heartbeat: asyncio.Task[None] | None = None

    # ---- lifecycle ----

    def start(self) -> None:
        if self._heartbeat is None:
            self._heartbeat = asyncio.create_task(self._heartbeat_loop())

    async def close(self) -> None:
        if self._background:  # a freeze being recorded is finished, not lost
            await asyncio.gather(*self._background, return_exceptions=True)
        if self._heartbeat:
            self._heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._heartbeat
            self._heartbeat = None
        for account_id in list(self._entries):
            await self._drop(account_id)

    async def _heartbeat_loop(self) -> None:
        """Never stops: idle connections are closed and ownership is renewed only here. A beat that fails (Redis
        restarting or out of reach) is simply tried again at the next one."""
        while True:
            await asyncio.sleep(OWNER_TTL / 3)
            try:
                await self.renew_and_reap()
            except RedisError as exc:
                log.warning("Pool heartbeat skipped, Redis did not answer: %s: %s", type(exc).__name__, exc)
            except Exception:
                log.exception("Pool heartbeat failed")

    async def renew_and_reap(self) -> None:
        now = time.monotonic()
        for account_id, entry in list(self._entries.items()):
            if not entry.lock.locked() and now - entry.last_used > entry.idle_timeout:
                await self._drop(account_id)
                continue
            if not entry.lock.locked() and not entry.client.is_connected():
                # The connection dropped and Telethon stopped retrying: drop it so the next use re-opens cleanly
                # instead of the pool handing out a disconnected client forever.
                log.warning("Account %s connection dropped, reopening on next use", account_id)
                await self._drop(account_id)
                continue
            try:
                await entry.owner_lock.reacquire()
            except LockError:
                log.warning("Lost ownership of account %s, disconnecting", account_id)
                await self._drop(account_id, release=False)

    # ---- ownership / connection ----

    def _owner_lock(self, account_id: int) -> Lock:
        return self._redis.lock(f"tg:account_owner:{account_id}", timeout=OWNER_TTL, blocking=False, thread_local=False)

    async def _open(self, account: TgAccount) -> _Entry:
        entry = self._entries.get(account.id)
        if entry is not None:
            return entry
        async with self._open_locks.setdefault(account.id, asyncio.Lock()):
            entry = self._entries.get(account.id)
            if entry is not None:
                return entry
            owner = self._owner_lock(account.id)
            if not await owner.acquire(token=self._worker_id.encode()):
                raise AccountBusy(f"Account {account.id} is connected by another worker")
            client = self._factory(account)
            if self._frozen_hook is not None and hasattr(client, "on_frozen"):
                account_id = account.id
                client.on_frozen = lambda exc, request: self._report_frozen(account_id, exc, request)
            try:
                async with self._holding(owner):  # Telethon's retries may outlast OWNER_TTL
                    await client.connect()
            except Exception as exc:
                with contextlib.suppress(LockError):
                    await owner.release()
                with contextlib.suppress(Exception):
                    await client.disconnect()
                await self._connect_failed(account, exc)
                raise self._unreachable(exc) from exc
            entry = _Entry(client=client, owner_lock=owner, idle_timeout=get_settings().tg_idle_timeout_minutes * 60)
            self._entries[account.id] = entry
        await self._connected(account)
        return entry

    def _report_frozen(self, account_id: int, exc: BaseException, request: str) -> None:
        """From inside a request (it must not wait): the hook runs in the background, once a minute at most."""
        now = time.monotonic()
        if (
            self._frozen_hook is None
            or now - self._frozen_reported.get(account_id, -FROZEN_REPORT_GAP) < FROZEN_REPORT_GAP
        ):
            return
        self._frozen_reported[account_id] = now
        hook = self._frozen_hook

        async def run() -> None:
            try:
                await hook(account_id, exc, request)
            except Exception:
                log.exception("Could not record the freeze of account %s", account_id)

        task = asyncio.create_task(run())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    @contextlib.asynccontextmanager
    async def _holding(self, owner: Lock) -> AsyncIterator[None]:
        """Keep renewing the ownership while a (possibly long) connect runs."""

        async def renew() -> None:
            while True:
                await asyncio.sleep(OWNER_TTL / 3)
                with contextlib.suppress(LockError, RedisError):  # a Redis hiccup must not fail the connect
                    await owner.reacquire()

        task = asyncio.create_task(renew())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    @staticmethod
    def _unreachable(exc: BaseException) -> BaseException:
        """A network failure becomes `AccountUnreachable`; a session error or anything else stays as it is."""
        if isinstance(exc, (*DEAD_SESSION_ERRORS, AccountUnreachable)):
            return exc
        return AccountUnreachable(exc) if isinstance(exc, OSError | ProxyError) else exc  # proxy refused, too

    async def _connect_failed(self, account: TgAccount, exc: BaseException) -> None:
        """Report why a connect failed: a refused session to `dead_hook`, a network failure to `unreachable_hook`."""
        hook: Callable[[int, BaseException], Awaitable[object]] | None
        if isinstance(exc, DEAD_SESSION_ERRORS):  # the session died before any task could see it
            hook = self._dead_hook
        elif isinstance(self._unreachable(exc), AccountUnreachable):
            log.warning("Account %s: no connection to Telegram (%s: %s)", account.id, type(exc).__name__, exc)
            hook = self._unreachable_hook
        else:
            return
        if hook is not None:
            try:
                await hook(account.id, exc)
            except Exception:
                log.exception("Could not record the connection failure of account %s", account.id)

    async def _connected(self, account: TgAccount) -> None:
        """A connection works again: clear the account's NO_CONNECTION mark."""
        if account.last_error == NO_CONNECTION and self._unreachable_hook is not None:
            try:
                await self._unreachable_hook(account.id, None)
            except Exception:
                log.exception("Could not clear the connection mark of account %s", account.id)
            account.last_error = None

    async def _ensure_connected(self, entry: _Entry, account: TgAccount) -> None:
        """Reconnect a cached client whose connection dropped (Telethon gave up retrying), so the pool never hands
        out a disconnected client (ConnectionError: Cannot send requests while disconnected). Called while holding
        the account's gate. A session Telegram refuses on reconnect is reported to `dead_hook`, as on first connect."""
        if entry.client.is_connected():
            return
        log.warning("Account %s was disconnected; reconnecting before use", account.id)
        try:
            async with self._holding(entry.owner_lock):
                await entry.client.connect()
        except Exception as exc:
            await self._drop(account.id)
            await self._connect_failed(account, exc)
            raise self._unreachable(exc) from exc

    async def _drop(self, account_id: int, release: bool = True) -> None:
        entry = self._entries.pop(account_id, None)
        if entry is None:
            return
        with contextlib.suppress(Exception):
            await entry.client.disconnect()
        if release:
            with contextlib.suppress(LockError, RedisError):  # without Redis the lock just runs out (OWNER_TTL)
                await entry.owner_lock.release()

    async def forget(self, account_id: int) -> None:
        """Disconnect an account (e.g. session became dead, account removed or credentials changed)."""
        await self._drop(account_id)

    # ---- public API ----

    async def _run_hook(self, entry: _Entry, account: TgAccount, wait: float, activity: ActivityOptions) -> None:
        assert self._idle_hook is not None
        try:
            async with asyncio.timeout(wait):
                await self._idle_hook(entry.client, account, wait, activity)
        except TimeoutError:
            log.warning("Idle activity of account %s overran its budget of %.1f s", account.id, wait)
        except Exception:
            # Activity must never break sending; a dead session will be detected by the send itself.
            log.exception("Idle activity of account %s failed", account.id)

    async def _wait(self, entry: _Entry, account: TgAccount, wait: float, activity: ActivityOptions | None) -> bool:
        """Sleep `wait` seconds, filling the pause with the idle hook when allowed. Never longer than `wait`.
        Returns True when an urgent use of the account interrupted the pause (the caller must step aside)."""
        deadline = time.monotonic() + wait
        settings = get_settings()
        preempt = entry.lock.preempt
        if (
            activity is not None
            and self._idle_hook
            and settings.activity_enabled
            and wait >= settings.activity_min_budget
        ):
            hook = asyncio.ensure_future(self._run_hook(entry, account, wait, activity))
            stop = asyncio.ensure_future(preempt.wait())
            await asyncio.wait({hook, stop}, return_when=asyncio.FIRST_COMPLETED)
            if stop.done():
                hook.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await hook
                return True
            stop.cancel()
        rest = deadline - time.monotonic()
        if rest > 0:
            try:
                async with asyncio.timeout(rest):
                    await preempt.wait()
                return True
            except TimeoutError:
                pass
        return False

    @contextlib.asynccontextmanager
    async def client(
        self,
        account: TgAccount,
        *,
        send: bool = False,
        interval: float | None = None,
        activity: ActivityOptions | None = None,
        keep_alive: bool = False,
        urgent: bool = False,
    ) -> AsyncIterator[TelegramClient]:
        """Exclusive use of the account's client. With send=True waits for the account's send interval
        (`interval` of the campaign or the default); with `activity` options the wait is filled by the idle hook.
        `urgent` (owner's tasks) goes ahead of other waiters, interrupts their pause and waits only the minimal
        interval between two sends."""
        entry = await self._open(account)
        if keep_alive:  # the account is working: keep the connection long after this use
            entry.idle_timeout = max(entry.idle_timeout, get_settings().tg_keep_alive_minutes * 60)
        gate = entry.lock
        await gate.acquire(urgent)
        try:
            await self._ensure_connected(entry, account)
            interval = self._min_interval if interval is None or urgent else interval
            if send and interval:
                deadline = entry.last_send + interval  # the pause is kept even if urgent sends step in
                while (wait := max(deadline, entry.last_send + self._min_interval) - time.monotonic()) > 0:
                    if urgent:
                        await asyncio.sleep(wait)
                        break
                    if not await self._wait(entry, account, wait, activity):
                        break
                    entry.last_used = time.monotonic()  # not idle: the reaper must not drop it meanwhile
                    await gate.release()  # an urgent task waits for the account: let it go first
                    await gate.acquire()
            try:
                yield entry.client
            finally:
                entry.last_used = time.monotonic()
                if send:
                    entry.last_send = entry.last_used
        finally:
            await gate.release()

    @property
    def connected_accounts(self) -> list[int]:
        return list(self._entries)
