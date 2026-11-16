"""Premium for accounts bought by card (ADR-045): the orders, their rules and their states. The Telegram part is in
`services/telegram/premium_buy.py`, the jobs in the worker. The card itself never passes through here."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PremiumOrder, TgAccount
from app.models.enums import OPEN_PREMIUM_STATUSES, AccountEventType, AccountStatus, PremiumOrderStatus
from app.services.errors import ServiceError
from app.services.events import account_event
from app.services.telegram.premium import track_premium

MAX_BATCH = 10  # accounts in one purchase: one card paying for many accounts at once looks like fraud to the bank
STALE = timedelta(hours=2)  # an order nobody continued; a payment in progress is not replaced before this
TOKEN_TTL = 900  # seconds the one-time card token waits in Redis for the worker
CHECK_EVERY = 20  # seconds between looks for Premium after a payment
CHECK_ATTEMPTS = 6


def token_key(order_id: int) -> str:
    return f"premium:token:{order_id}"


class PremiumInputError(ServiceError):
    code = "PREMIUM_INPUT"
    kind = "conflict"


@dataclass
class Skipped:
    account_id: int
    reason: str  # ALREADY_PREMIUM / ACCOUNT_NOT_ACTIVE / IN_PROGRESS


def _now() -> datetime:
    return datetime.now(UTC)


async def create_orders(
    db: AsyncSession, user_id: int, accounts: list[TgAccount], now: datetime | None = None
) -> tuple[list[PremiumOrder], list[Skipped]]:
    """One order per account. Premium already on, a dead account, or a payment already under way (a second one would be
    charged twice) are skipped with a reason; an order that only asked for the price is replaced. Caller commits."""
    now = now or _now()
    if not accounts:
        raise PremiumInputError("Choose at least one account", code="NO_ACCOUNTS", kind="invalid")
    if len(accounts) > MAX_BATCH:
        raise PremiumInputError(
            f"At most {MAX_BATCH} accounts at a time",
            code="TOO_MANY_ACCOUNTS",
            kind="invalid",
            params={"max": MAX_BATCH},
        )
    ids = [a.id for a in accounts]
    open_orders = list(
        await db.scalars(
            select(PremiumOrder).where(PremiumOrder.account_id.in_(ids), PremiumOrder.status.in_(OPEN_PREMIUM_STATUSES))
        )
    )
    by_account: dict[int, list[PremiumOrder]] = {}
    for order in open_orders:
        by_account.setdefault(order.account_id, []).append(order)
    orders: list[PremiumOrder] = []
    skipped: list[Skipped] = []
    for account in accounts:
        if account.is_premium:
            skipped.append(Skipped(account.id, "ALREADY_PREMIUM"))
            continue
        if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
            skipped.append(Skipped(account.id, "ACCOUNT_NOT_ACTIVE"))
            continue
        mine = by_account.get(account.id, [])
        paying = [
            o
            for o in mine
            if o.status in (PremiumOrderStatus.PAYING, PremiumOrderStatus.VERIFICATION, PremiumOrderStatus.CHECKING)
            and o.updated_at >= now - STALE
        ]
        if paying:
            skipped.append(Skipped(account.id, "IN_PROGRESS"))
            continue
        for old in mine:  # only a price was asked (or it is stale): the new order replaces it
            old.status, old.error_code = PremiumOrderStatus.CANCELLED, "REPLACED"
        order = PremiumOrder(user_id=user_id, account_id=account.id, status=PremiumOrderStatus.QUOTING)
        db.add(order)
        orders.append(order)
    await db.flush()
    return orders, skipped


async def start_payment(db: AsyncSession, redis: Any, order: PremiumOrder, token: str) -> None:
    """The browser gave the card token: keep it for the worker (seconds, in Redis, never in the database)."""
    if order.status != PremiumOrderStatus.READY:
        raise PremiumInputError("The order is not waiting for a payment", code="ORDER_NOT_READY")
    await redis.set(token_key(order.id), token, ex=TOKEN_TTL)
    order.status, order.error_code, order.error_text = PremiumOrderStatus.PAYING, None, None
    await db.flush()


def on_provider_page(order: PremiumOrder) -> bool:
    """The order sends the user to the provider's own payment page (ADR-055), not to a bank's 3-D Secure page."""
    return order.error_code == "PAY_ON_PAGE" or "/apm/tokenize/" in (order.verification_url or "")


def request_check(order: PremiumOrder) -> None:
    """The user says the payment is done: look for Premium on the account. A check that seems stuck ("checking") may
    be started again."""
    if order.status not in (PremiumOrderStatus.VERIFICATION, PremiumOrderStatus.CHECKING):
        raise PremiumInputError("The order is not waiting for the bank", code="ORDER_NOT_AWAITING_CONFIRMATION")
    page = on_provider_page(order)
    order.status, order.attempts = PremiumOrderStatus.CHECKING, 0
    order.error_code = "PAY_ON_PAGE" if page else None  # the page order keeps its mark: it can still be cancelled


def request_stop_renewal(order: PremiumOrder) -> None:
    """Only a paid order has a renewal to switch off; one being switched off is not asked twice."""
    if order.status != PremiumOrderStatus.PAID:
        raise PremiumInputError("Only a paid order renews", code="ORDER_NOT_PAID")
    if order.renewal == "stopping":
        raise PremiumInputError("The renewal is being switched off", code="RENEWAL_STOPPING", kind="conflict")
    order.stop_renewal, order.renewal, order.renewal_note = True, "stopping", None


def cancel(order: PremiumOrder) -> None:
    """Only before money moves: a payment that is already under way is not cancelled from here."""
    # The provider's own page: Telegram never got a card token from it, so no money moved through this order.
    on_page = order.status in (PremiumOrderStatus.VERIFICATION, PremiumOrderStatus.CHECKING) and on_provider_page(order)
    if order.status not in (PremiumOrderStatus.QUOTING, PremiumOrderStatus.READY) and not on_page:
        raise PremiumInputError("A payment that has started cannot be cancelled here", code="ORDER_NOT_CANCELLABLE")
    order.status = PremiumOrderStatus.CANCELLED


def fail(order: PremiumOrder, code: str, text: str | None = None) -> None:
    order.status, order.error_code, order.error_text = PremiumOrderStatus.FAILED, code, (text or "")[:500] or None
    order.verification_url = None


def complete(
    db: AsyncSession, order: PremiumOrder, account: TgAccount, until: datetime, now: datetime | None = None
) -> None:
    """Premium is on: remember it on the account (the same fields the Premium tracking uses) and close the order."""
    now = now or _now()
    was = account.is_premium
    track_premium(account, True, now)
    account.premium_until = until
    order.status, order.paid_at, order.paid_until = PremiumOrderStatus.PAID, now, until
    order.error_code = order.error_text = order.verification_url = None
    if not was:
        account_event(
            db, account.id, AccountEventType.PREMIUM_CHANGED, premium=True, via="premiumbot", until=until.isoformat()
        )
