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

from redis.asyncio import Redis
from redis.asyncio.lock import Lock
from redis.exceptions import LockError
from telethon import TelegramClient

from app.core.config import get_settings
from app.models import TgAccount
from app.services.telegram.accounts import DEAD_SESSION_ERRORS
from app.services.telegram.activity import ActivityOptions
from app.services.telegram.client import client_for_account

log = logging.getLogger(__name__)

OWNER_TTL = 60  # seconds; renewed by heartbeat every OWNER_TTL / 3


# Fills the pause before a send: (connected client, account, budget seconds, campaign options).
# Must return within the budget (ActivityRunner).
IdleHook = Callable[[TelegramClient, TgAccount, float, ActivityOptions], Awaitable[object]]


# Called when Telegram refuses the session on connecting (revoked, duplicated…): the worker marks the account dead.
DeadHook = Callable[[int, BaseException], Awaitable[object]]


class AccountBusy(Exception):
    """The account is connected by another worker process; retry the task later."""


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
    ) -> None:
        self._redis = redis
        self._worker_id = worker_id
        self._factory = client_factory
        self._min_interval = get_settings().tg_min_send_interval if min_send_interval is None else min_send_interval
        self._idle_hook = idle_hook
        self._dead_hook = dead_hook
        self._entries: dict[int, _Entry] = {}
        self._open_lock = asyncio.Lock()
        self._heartbeat: asyncio.Task[None] | None = None

    # ---- lifecycle ----

    def start(self) -> None:
        if self._heartbeat is None:
            self._heartbeat = asyncio.create_task(self._heartbeat_loop())

    async def close(self) -> None:
        if self._heartbeat:
            self._heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._heartbeat
            self._heartbeat = None
        for account_id in list(self._entries):
            await self._drop(account_id)

    async def _heartbeat_loop(self) -> None:
        while True:
            await asyncio.sleep(OWNER_TTL / 3)
            await self.renew_and_reap()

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
        async with self._open_lock:
            entry = self._entries.get(account.id)
            if entry is not None:
                return entry
            owner = self._owner_lock(account.id)
            if not await owner.acquire(token=self._worker_id.encode()):
                raise AccountBusy(f"Account {account.id} is connected by another worker")
            client = self._factory(account)
            try:
                await client.connect()
            except Exception as exc:
                await owner.release()
                if isinstance(exc, DEAD_SESSION_ERRORS) and self._dead_hook is not None:
                    # The session died before any task could see it: record it here, for every kind of task.
                    with contextlib.suppress(Exception):
                        await client.disconnect()
                    try:
                        await self._dead_hook(account.id, exc)
                    except Exception:
                        log.exception("Could not mark account %s as dead", account.id)
                raise
            entry = _Entry(client=client, owner_lock=owner, idle_timeout=get_settings().tg_idle_timeout_minutes * 60)
            self._entries[account.id] = entry
            return entry

    async def _ensure_connected(self, entry: _Entry, account: TgAccount) -> None:
        """Reconnect a cached client whose connection dropped (Telethon gave up retrying), so the pool never hands
        out a disconnected client (ConnectionError: Cannot send requests while disconnected). Called while holding
        the account's gate. A session Telegram refuses on reconnect is reported to `dead_hook`, as on first connect."""
        if entry.client.is_connected():
            return
        log.warning("Account %s was disconnected; reconnecting before use", account.id)
        try:
            await entry.client.connect()
        except Exception as exc:
            await self._drop(account.id)
            if isinstance(exc, DEAD_SESSION_ERRORS) and self._dead_hook is not None:
                try:
                    await self._dead_hook(account.id, exc)
                except Exception:
                    log.exception("Could not mark account %s as dead", account.id)
            raise

    async def _drop(self, account_id: int, release: bool = True) -> None:
        entry = self._entries.pop(account_id, None)
        if entry is None:
            return
        with contextlib.suppress(Exception):
            await entry.client.disconnect()
        if release:
            with contextlib.suppress(LockError):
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
