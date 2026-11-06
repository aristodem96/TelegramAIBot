"""Pool of connected Telethon clients for all accounts, shared by tasks in one worker process.

Guarantees:
- One live connection per account across ALL worker processes (Redis ownership lock with heartbeat),
  otherwise Telegram invalidates the session (AUTH_KEY_DUPLICATED).
- Inside a process, operations of one account run sequentially (asyncio.Lock); different accounts run in parallel.
- Minimal interval between two sends of the same account (settings.tg_min_send_interval).
- The pause before a send can be filled by an idle hook (account activity, ADR-018) within a hard time budget;
  hook errors never affect the send.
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
from app.services.telegram.activity import ActivityOptions
from app.services.telegram.client import client_for_account

log = logging.getLogger(__name__)

OWNER_TTL = 60  # seconds; renewed by heartbeat every OWNER_TTL / 3


# Fills the pause before a send: (connected client, account, budget seconds, campaign options).
# Must return within the budget (ActivityRunner).
IdleHook = Callable[[TelegramClient, TgAccount, float, ActivityOptions], Awaitable[object]]


class AccountBusy(Exception):
    """The account is connected by another worker process; retry the task later."""


@dataclass
class _Entry:
    client: TelegramClient
    owner_lock: Lock
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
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
    ) -> None:
        self._redis = redis
        self._worker_id = worker_id
        self._factory = client_factory
        self._min_interval = get_settings().tg_min_send_interval if min_send_interval is None else min_send_interval
        self._idle_hook = idle_hook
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
            except Exception:
                await owner.release()
                raise
            entry = _Entry(client=client, owner_lock=owner, idle_timeout=get_settings().tg_idle_timeout_minutes * 60)
            self._entries[account.id] = entry
            return entry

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

    async def _wait(self, entry: _Entry, account: TgAccount, wait: float, activity: ActivityOptions | None) -> None:
        """Sleep `wait` seconds, filling the pause with the idle hook when allowed. Never longer than `wait`."""
        deadline = time.monotonic() + wait
        settings = get_settings()
        if (
            activity is not None
            and self._idle_hook
            and settings.activity_enabled
            and wait >= settings.activity_min_budget
        ):
            try:
                async with asyncio.timeout(wait):
                    await self._idle_hook(entry.client, account, wait, activity)
            except TimeoutError:
                log.warning("Idle activity of account %s overran its budget of %.1f s", account.id, wait)
            except Exception:
                # Activity must never break sending; a dead session will be detected by the send itself.
                log.exception("Idle activity of account %s failed", account.id)
        rest = deadline - time.monotonic()
        if rest > 0:
            await asyncio.sleep(rest)

    @contextlib.asynccontextmanager
    async def client(
        self,
        account: TgAccount,
        *,
        send: bool = False,
        interval: float | None = None,
        activity: ActivityOptions | None = None,
        keep_alive: bool = False,
    ) -> AsyncIterator[TelegramClient]:
        """Exclusive use of the account's client. With send=True waits for the account's send interval
        (`interval` of the campaign or the default); with `activity` options the wait is filled by the idle hook."""
        entry = await self._open(account)
        if keep_alive:  # the account is working: keep the connection long after this use
            entry.idle_timeout = max(entry.idle_timeout, get_settings().tg_keep_alive_minutes * 60)
        async with entry.lock:
            interval = self._min_interval if interval is None else interval
            if send and interval:
                wait = entry.last_send + interval - time.monotonic()
                if wait > 0:
                    await self._wait(entry, account, wait, activity)
            try:
                yield entry.client
            finally:
                entry.last_used = time.monotonic()
                if send:
                    entry.last_send = entry.last_used

    @property
    def connected_accounts(self) -> list[int]:
        return list(self._entries)
