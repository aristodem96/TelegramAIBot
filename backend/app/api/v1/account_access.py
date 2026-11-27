"""Access to an account (ADR-034): the latest messages from Telegram (login codes), the active sessions and ending a
foreign one, and the end of Premium. Telegram is reached by the worker (one connection per account); the panel polls.

The account's owner uses `/accounts/{id}/telegram/...`; the owner of the service reaches every account through
`/admin/accounts/{id}/telegram/...` (admins do not). Results are private to whoever asked."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from redis.asyncio import Redis

from app.api.deps import CurrentUser, Db, Owner, client_ip, get_owned_or_404, get_redis, get_result_store, get_throttle
from app.api.errors import ApiError, NotFound
from app.api.queue import Queue, get_queue
from app.api.v1.accounts import _outs
from app.models import TgAccount, User
from app.models.enums import AccountEventType, AccountStatus
from app.schemas.accounts import (
    AccountOut,
    PremiumTermIn,
    SessionOut,
    SessionResetIn,
    SessionResetOut,
    SessionsOut,
    TelegramCodesOut,
    TelegramMessageOut,
)
from app.services.auth import Throttle
from app.services.events import account_event, audit
from app.services.job_results import ResultStore
from app.services.telegram.premium import add_months

router = APIRouter(tags=["accounts"])

CODES, SESSIONS, RESET = "tg_codes", "tg_sessions", "tg_session_reset"
REQUESTS_PER_HOUR = 300  # the panel re-reads the codes every few seconds while the block is open
AUDIT_EVERY = timedelta(minutes=10)  # one audit entry per viewer and account while the codes are watched

Store = Annotated[ResultStore, Depends(get_result_store)]
Q = Annotated[Queue, Depends(get_queue)]
T = Annotated[Throttle, Depends(get_throttle)]


def _usable(account: TgAccount) -> TgAccount:
    if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        raise ApiError(409, "ACCOUNT_NOT_ACTIVE", "The account is not connected")
    return account


async def _any_account(db: Db, account_id: int) -> TgAccount:
    account = await db.get(TgAccount, account_id)
    if account is None:
        raise NotFound("TgAccount")
    return account


async def _start(kind: str, account: TgAccount, actor: User, queue: Queue, store: ResultStore, throttle: Throttle,
                 **fields: Any) -> str:  # fmt: skip
    key = f"throttle:account_access:{actor.id}"
    await throttle.check(key, REQUESTS_PER_HOUR)
    await throttle.hit(key, 3600)
    result_id = await store.create(kind, actor.id, account_id=account.id, **fields)
    await queue.enqueue("account_access", kind, result_id, account=account.id, job_id=f"{kind}:{result_id}")
    return result_id


async def _result(store: ResultStore, kind: str, result_id: str, user_id: int) -> dict[str, Any]:
    data = await store.get(kind, result_id)
    if data is None or data.get("user_id") != user_id:  # expired, unknown or someone else's: the same answer
        raise NotFound("Result")
    return data


def _codes_out(result_id: str, data: dict[str, Any]) -> TelegramCodesOut:
    return TelegramCodesOut(
        id=result_id,
        status=data["status"],
        items=[TelegramMessageOut(**i) for i in data.get("items", [])],
        error_code=data.get("error_code"),
        error_text=data.get("error_text"),
    )


def _sessions_out(result_id: str, data: dict[str, Any]) -> SessionsOut:
    return SessionsOut(
        id=result_id,
        status=data["status"],
        items=[SessionOut(**i) for i in data.get("items", [])],
        error_code=data.get("error_code"),
        error_text=data.get("error_text"),
    )


def _reset_out(result_id: str, data: dict[str, Any]) -> SessionResetOut:
    return SessionResetOut(
        id=result_id, status=data["status"], error_code=data.get("error_code"), error_text=data.get("error_text")
    )


async def _audit_codes(db: Db, redis: Redis, actor: User, account: TgAccount, ip: str | None) -> None:
    """Who looked at the codes of which account: one entry per viewer and account every 10 minutes."""
    if await redis.set(f"audit:tg_codes:{actor.id}:{account.id}", 1, nx=True, ex=int(AUDIT_EVERY.total_seconds())):
        audit(db, actor.id, "account.telegram_codes", "tg_account", account.id, ip=ip, account_user_id=account.user_id)
        await db.commit()


# ---- the account's owner ----


@router.post("/accounts/{account_id}/telegram/codes", status_code=202)
async def start_codes(account_id: int, request: Request, user: CurrentUser, db: Db, queue: Q, store: Store,
                      throttle: T, redis: Annotated[Redis, Depends(get_redis)]) -> TelegramCodesOut:  # fmt: skip
    """Reads the latest messages from Telegram (login codes) of the account; poll the result."""
    account = _usable(await get_owned_or_404(db, TgAccount, account_id, user.id))
    result_id = await _start(CODES, account, user, queue, store, throttle)
    await _audit_codes(db, redis, user, account, client_ip(request))
    return _codes_out(result_id, {"status": "pending"})


@router.post("/accounts/{account_id}/telegram/sessions", status_code=202)
async def start_sessions(
    account_id: int, user: CurrentUser, db: Db, queue: Q, store: Store, throttle: T
) -> SessionsOut:
    """Lists the logged-in sessions of the account; poll the result."""
    account = _usable(await get_owned_or_404(db, TgAccount, account_id, user.id))
    result_id = await _start(SESSIONS, account, user, queue, store, throttle)
    return _sessions_out(result_id, {"status": "pending"})


@router.post("/accounts/{account_id}/telegram/sessions/reset", status_code=202)
async def start_reset(account_id: int, body: SessionResetIn, request: Request, user: CurrentUser, db: Db, queue: Q,
                      store: Store, throttle: T) -> SessionResetOut:  # fmt: skip
    """Ends another session of the account (e.g. of a Premium seller after the purchase); poll the result.
    The service's own session cannot be ended; Telegram refuses while our session is younger than 24 hours."""
    account = _usable(await get_owned_or_404(db, TgAccount, account_id, user.id))
    result_id = await _start(RESET, account, user, queue, store, throttle, hash=body.hash, ip=client_ip(request))
    return _reset_out(result_id, {"status": "pending"})


@router.get("/accounts/telegram/codes/{result_id}")
async def get_codes(result_id: str, user: CurrentUser, store: Store) -> TelegramCodesOut:
    return _codes_out(result_id, await _result(store, CODES, result_id, user.id))


@router.get("/accounts/telegram/sessions/{result_id}")
async def get_sessions(result_id: str, user: CurrentUser, store: Store) -> SessionsOut:
    return _sessions_out(result_id, await _result(store, SESSIONS, result_id, user.id))


@router.get("/accounts/telegram/session-resets/{result_id}")
async def get_reset(result_id: str, user: CurrentUser, store: Store) -> SessionResetOut:
    return _reset_out(result_id, await _result(store, RESET, result_id, user.id))


@router.put("/accounts/{account_id}/premium")
async def set_premium_term(account_id: int, body: PremiumTermIn, user: CurrentUser, db: Db) -> AccountOut:
    """When the account's Premium ends: a date or a number of months (from when Premium appeared, else from now).
    Telegram does not tell the date, so the panel asks. Both empty = unknown."""
    account = await get_owned_or_404(db, TgAccount, account_id, user.id)
    if (body.until or body.months) and not account.is_premium:
        raise ApiError(409, "PREMIUM_NOT_ACTIVE", "The account has no Premium")
    now = datetime.now(UTC)
    if body.months:
        until = add_months(account.premium_since or now, body.months)
    else:
        until = body.until
    if until is not None and until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    if until is not None and not now - timedelta(days=1) <= until <= now + timedelta(days=400):
        raise ApiError(422, "PREMIUM_TERM_INVALID", "The end of Premium must be between yesterday and a year ahead")
    account.premium_until = until
    account_event(db, account.id, AccountEventType.PREMIUM_TERM, until=until.isoformat() if until else None)
    await db.commit()
    return (await _outs(db, [account]))[0]


# ---- the owner of the service: every account ----


@router.post("/admin/accounts/{account_id}/telegram/codes", status_code=202, tags=["admin"])
async def owner_start_codes(account_id: int, request: Request, owner: Owner, db: Db, queue: Q, store: Store,
                            throttle: T, redis: Annotated[Redis, Depends(get_redis)]) -> TelegramCodesOut:  # fmt: skip
    """The owner of the service reads the Telegram codes of any user's account (audited). Poll the same result URL
    as a user does."""
    account = _usable(await _any_account(db, account_id))
    result_id = await _start(CODES, account, owner, queue, store, throttle)
    await _audit_codes(db, redis, owner, account, client_ip(request))
    return _codes_out(result_id, {"status": "pending"})


@router.post("/admin/accounts/{account_id}/telegram/sessions", status_code=202, tags=["admin"])
async def owner_start_sessions(
    account_id: int, owner: Owner, db: Db, queue: Q, store: Store, throttle: T
) -> SessionsOut:
    account = _usable(await _any_account(db, account_id))
    result_id = await _start(SESSIONS, account, owner, queue, store, throttle)
    return _sessions_out(result_id, {"status": "pending"})


@router.post("/admin/accounts/{account_id}/telegram/sessions/reset", status_code=202, tags=["admin"])
async def owner_start_reset(account_id: int, body: SessionResetIn, request: Request, owner: Owner, db: Db, queue: Q,
                            store: Store, throttle: T) -> SessionResetOut:  # fmt: skip
    account = _usable(await _any_account(db, account_id))
    result_id = await _start(RESET, account, owner, queue, store, throttle, hash=body.hash, ip=client_ip(request))
    return _reset_out(result_id, {"status": "pending"})
