"""Buy Telegram Premium for accounts by card (ADR-045). The card never reaches the server: the browser gives it to the
payment provider and sends only the one-time token to `/pay`."""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.api.deps import CurrentUser, Db, RedisDep, get_owned_or_404
from app.api.errors import NotFound
from app.api.naming import account_name
from app.api.queue import Queue, get_queue
from app.models import PremiumOrder, TgAccount
from app.models.enums import PremiumOrderStatus
from app.schemas.premium import PremiumCreate, PremiumCreateOut, PremiumOrderOut, PremiumPayIn, PremiumSkipped
from app.services import premium as service
from app.services.telegram.premium_buy import SUPPORTED_PROVIDERS

router = APIRouter(prefix="/premium", tags=["premium"])

RECENT = timedelta(days=1)


def _out(order: PremiumOrder, names: dict[int, str]) -> PremiumOrderOut:
    out = PremiumOrderOut.model_validate(order)
    out.account_name = names.get(order.account_id)
    out.supported = order.provider in SUPPORTED_PROVIDERS and bool(order.tokenize_url and order.public_token)
    if order.status != PremiumOrderStatus.READY:  # the card form needs them only while the order waits for the card
        out.tokenize_url = out.public_token = None
    if order.status != PremiumOrderStatus.VERIFICATION:
        out.verification_url = None
    return out


async def _names(db: Db, user_id: int) -> dict[int, str]:
    return {a.id: account_name(a) for a in await db.scalars(select(TgAccount).where(TgAccount.user_id == user_id))}


async def _order(db: Db, order_id: int, user_id: int) -> PremiumOrder:
    return await get_owned_or_404(db, PremiumOrder, order_id, user_id)


@router.get("/orders")
async def list_orders(user: CurrentUser, db: Db) -> list[PremiumOrderOut]:
    """Orders of the last day (and any still open), newest first: the page polls this while a purchase is under way."""
    since = datetime.now(UTC) - RECENT
    rows = await db.scalars(
        select(PremiumOrder)
        .where(PremiumOrder.user_id == user.id, PremiumOrder.updated_at >= since)
        .order_by(PremiumOrder.id.desc())
        .limit(100)
    )
    names = await _names(db, user.id)
    return [_out(o, names) for o in rows]


@router.post("/orders", status_code=201)
async def create_orders(
    body: PremiumCreate, user: CurrentUser, db: Db, queue: Annotated[Queue, Depends(get_queue)]
) -> PremiumCreateOut:
    """One order per account; the worker asks @PremiumBot for the price (poll `GET /orders` until `ready`)."""
    accounts = list(
        await db.scalars(select(TgAccount).where(TgAccount.user_id == user.id, TgAccount.id.in_(set(body.account_ids))))
    )
    if len(accounts) != len(set(body.account_ids)):
        accounts_found = {a.id for a in accounts}
        raise NotFound(f"TgAccount {sorted(set(body.account_ids) - accounts_found)[0]}")
    orders, skipped = await service.create_orders(db, user.id, accounts)
    for order in orders:
        order.stop_renewal = body.stop_renewal
    await db.commit()
    for order in orders:
        await queue.enqueue("premium_quote", order.id, account=order.account_id, job_id=f"premium_quote:{order.id}")
    for order in orders:
        await db.refresh(order)  # the columns the database fills in (`updated_at`) are read after the commit
    names = await _names(db, user.id)
    return PremiumCreateOut(
        orders=[_out(o, names) for o in orders],
        skipped=[PremiumSkipped(account_id=s.account_id, reason=s.reason) for s in skipped],
        max_batch=service.MAX_BATCH,
    )


@router.post("/orders/{order_id}/pay")
async def pay_order(
    order_id: int,
    body: PremiumPayIn,
    user: CurrentUser,
    db: Db,
    redis: RedisDep,
    queue: Annotated[Queue, Depends(get_queue)],
) -> PremiumOrderOut:
    """Pay with the card token the browser got from the provider. The worker gives it to the account's payment form."""
    order = await _order(db, order_id, user.id)
    await service.start_payment(db, redis, order, body.token)
    await db.commit()
    await db.refresh(order)
    await queue.enqueue(
        "premium_pay",
        order.id,
        account=order.account_id,
        job_id=f"premium_pay:{order.id}:{int(datetime.now(UTC).timestamp())}",
    )
    return _out(order, await _names(db, user.id))


@router.post("/orders/{order_id}/check")
async def check_order(
    order_id: int, user: CurrentUser, db: Db, queue: Annotated[Queue, Depends(get_queue)]
) -> PremiumOrderOut:
    """The bank confirmed the payment: look for Premium on the account."""
    order = await _order(db, order_id, user.id)
    service.request_check(order)
    await db.commit()
    await db.refresh(order)
    await queue.enqueue(
        "premium_check",
        order.id,
        account=order.account_id,
        job_id=f"premium_check:{order.id}:{int(datetime.now(UTC).timestamp())}",
    )
    return _out(order, await _names(db, user.id))


@router.post("/orders/{order_id}/stop-renewal")
async def premium_order_stop_renewal(
    order_id: int, user: CurrentUser, db: Db, queue: Annotated[Queue, Depends(get_queue)]
) -> PremiumOrderOut:
    """Switch the monthly renewal of a paid order off (`/stop` to @PremiumBot, ADR-056); also for one bought before."""
    order = await _order(db, order_id, user.id)
    service.request_stop_renewal(order)
    await db.commit()
    await db.refresh(order)
    await queue.enqueue(
        "premium_stop_renewal",
        order.id,
        account=order.account_id,
        job_id=f"premium_stop:{order.id}:{int(datetime.now(UTC).timestamp())}",
    )
    return _out(order, await _names(db, user.id))


@router.post("/orders/{order_id}/cancel")
async def cancel_order(order_id: int, user: CurrentUser, db: Db) -> PremiumOrderOut:
    """Drop an order before any money moved."""
    order = await _order(db, order_id, user.id)
    service.cancel(order)
    await db.commit()
    await db.refresh(order)
    return _out(order, await _names(db, user.id))
