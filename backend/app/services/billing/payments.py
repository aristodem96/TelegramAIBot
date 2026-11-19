"""Paying for a plan: invoice, confirmation (webhook or polling), activation (ADR-026)."""

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Payment, Plan, Subscription
from app.models.enums import PaymentStatus
from app.services.billing import payou
from app.services.billing.cryptobot import ASSET, CryptoPayClient, invoice_url
from app.services.billing.plans import Term, ensure_default_plans, get_plan, get_term
from app.services.billing.subscription import apply_payment, paid_day_value
from app.services.errors import ServiceError
from app.services.events import audit

log = logging.getLogger(__name__)

POLL_WINDOW = timedelta(days=2)  # unpaid invoices older than this are not asked about any more
CRYPTOBOT = "cryptobot"
# Payou blocks the payer's IP after 3 unpaid orders in a row (ADR-057): at most this many new orders an hour.
PAYOU_ORDERS_PER_HOUR = 3
# Payou statuses: words in the webhook docs, numbers in api/status2 (Payou support, 2026-11-18): 0 created, waiting for
# the card, 2 paid, 3 cancelled / declined / timed out.
PAYOU_PAID = frozenset({"2", "success"})
PAYOU_ENDED = frozenset(
    {"3", "cancelled", "canceled", "cancel", "expired", "error", "fail", "failed", "declined", "rejected"}
)
PAYOU_WAITING = frozenset({"0", "processing", "pending", "wait", "check"})


class PaymentError(ServiceError):
    code = "PAYMENT_ERROR"


def _now() -> datetime:
    return datetime.now(UTC)


async def _plan_and_term(db: AsyncSession, plan_code: str, days: int | None) -> tuple[Plan, Term]:
    await ensure_default_plans(db)
    plan = await get_plan(db, plan_code)
    if plan is None or not plan.is_active:
        raise PaymentError("This plan is not available", code="PLAN_NOT_FOUND", params={"plan": plan_code})
    term = await get_term(db, plan, days)
    if term is None:
        raise PaymentError("The plan is not sold for this term", code="TERM_NOT_FOUND", params={"days": days})
    return plan, term


async def create_payment(
    db: AsyncSession,
    client: CryptoPayClient,
    user_id: int,
    plan_code: str,
    now: datetime | None = None,
    days: int | None = None,
) -> Payment:
    """An invoice for the plan and term (its base period when `days` is None, ADR-058). A still valid unpaid invoice for
    the same plan and term is returned instead of a new one."""
    now = now or _now()
    plan, term = await _plan_and_term(db, plan_code, days)
    open_payment = await db.scalar(
        select(Payment).where(
            Payment.user_id == user_id,
            Payment.plan_id == plan.id,
            Payment.status == PaymentStatus.PENDING,
            Payment.expires_at > now + timedelta(minutes=5),
            Payment.pay_url.is_not(None),
            Payment.provider == CRYPTOBOT,
        )
    )
    if open_payment is not None and open_payment.amount == term.price_usdt and _days(open_payment, plan) == term.days:
        return open_payment
    payment = Payment(
        user_id=user_id,
        plan_id=plan.id,
        amount=term.price_usdt,
        amount_usdt=term.price_usdt,
        currency=ASSET,
        days=term.days,
    )
    db.add(payment)
    await db.flush()  # the id goes into the invoice payload
    minutes = get_settings().cryptobot_invoice_minutes
    invoice = await client.create_invoice(
        term.price_usdt,
        payload=str(payment.id),
        description=f"{plan.name}, {term.days} days",
        expires_in=minutes * 60,
    )
    payment.invoice_id = int(invoice["invoice_id"])
    payment.pay_url = invoice_url(invoice)
    payment.expires_at = now + timedelta(minutes=minutes)
    payment.raw = invoice
    audit(
        db, user_id, "payment.create", "payment", payment.id,
        plan=plan.code, amount=str(term.price_usdt), days=term.days,
    )  # fmt: skip
    return payment


async def _locked_subscription(db: AsyncSession, user_id: int) -> Subscription | None:
    return await db.scalar(select(Subscription).where(Subscription.user_id == user_id).with_for_update())


async def mark_paid(db: AsyncSession, invoice: dict[str, Any], now: datetime | None = None) -> Payment | None:
    """Apply a paid CryptoBot invoice. Safe to repeat (webhook retries, polling): the payment is activated once.

    Returns the payment, or None when the invoice is not ours or does not match (wrong amount / asset): nothing
    is activated then. Caller commits."""
    now = now or _now()
    try:
        payment_id = int(invoice.get("payload"))
        invoice_id = int(invoice["invoice_id"])
    except (TypeError, ValueError, KeyError):
        log.warning("Paid invoice without our payload: %s", invoice.get("invoice_id"))
        return None
    payment = await db.scalar(select(Payment).where(Payment.id == payment_id).with_for_update())
    if payment is None or payment.invoice_id != invoice_id:
        log.warning("Paid invoice %s does not match any payment", invoice_id)
        return None
    if payment.status == PaymentStatus.PAID:
        return payment  # a repeated notification
    try:
        paid_amount = Decimal(str(invoice.get("amount")))
    except ArithmeticError:
        paid_amount = Decimal(-1)
    if invoice.get("asset") != payment.currency or paid_amount != payment.amount:
        log.error(
            "Invoice %s paid with another amount / asset: %s", invoice_id, (invoice.get("amount"), invoice.get("asset"))
        )
        return None
    return await _activate(db, payment, invoice, now)


def _days(payment: Payment, plan: Plan) -> int:
    return payment.days or plan.period_days  # rows from before ADR-058 bought the base period


async def _activate(db: AsyncSession, payment: Payment, raw: dict[str, Any], now: datetime) -> Payment:
    """Extend the subscription by the paid plan and term (ADR-026, ADR-058). The payment row is locked by the caller.
    The term is valued at what was paid for it, not at today's price."""
    plan = await db.get(Plan, payment.plan_id)
    assert plan is not None
    paid = payment.amount_usdt if payment.amount_usdt is not None else payment.amount
    term = Term(_days(payment, plan), paid, None, None)
    sub = await _locked_subscription(db, payment.user_id)
    old_plan = await db.get(Plan, sub.plan_id) if sub else None
    until, credited = apply_payment(sub, old_plan, plan, now, term)
    day_value = paid_day_value(sub, plan, term, now)
    if sub is None:
        sub = Subscription(user_id=payment.user_id, plan_id=plan.id, started_at=now, active_until=until)
        db.add(sub)
    else:
        if sub.is_trial or sub.plan_id != plan.id or sub.active_until <= now:
            sub.started_at = now
        sub.plan_id, sub.is_trial, sub.active_until = plan.id, False, until
    sub.day_value_usdt = round(day_value, 4)
    payment.status = PaymentStatus.PAID
    payment.paid_at = now
    payment.applied_until = until
    payment.credited_days = Decimal(str(credited))
    payment.raw = raw
    audit(
        db, payment.user_id, "payment.paid", "payment", payment.id,
        plan=plan.code, until=until.isoformat(), provider=payment.provider,
    )  # fmt: skip
    await db.flush()
    return payment


async def sync_invoices(
    db: AsyncSession, client: CryptoPayClient, payments: list[Payment], now: datetime | None = None
) -> int:
    """Ask Crypto Pay about the given unpaid payments: paid ones are activated, ended ones marked expired.
    Returns the number of newly paid. Caller commits."""
    now = now or _now()
    pending = [p for p in payments if p.status == PaymentStatus.PENDING and p.invoice_id]
    if not pending:
        return 0
    by_invoice = {p.invoice_id: p for p in pending}
    paid = 0
    for invoice in await client.get_invoices(list(by_invoice)):
        payment = by_invoice.get(invoice.get("invoice_id"))
        if payment is None:
            continue
        status = invoice.get("status")
        if status == "paid":
            paid += await mark_paid(db, invoice, now) is not None
        elif status == "expired" or (payment.expires_at and payment.expires_at < now - timedelta(minutes=5)):
            payment.status = PaymentStatus.EXPIRED
    return paid


async def pending_payments(
    db: AsyncSession, now: datetime | None = None, user_id: int | None = None, provider: str = "cryptobot"
) -> list[Payment]:
    now = now or _now()
    query = select(Payment).where(
        Payment.status == PaymentStatus.PENDING, Payment.provider == provider, Payment.created_at > now - POLL_WINDOW
    )
    if provider == CRYPTOBOT:
        query = query.where(Payment.invoice_id.is_not(None))
    if user_id is not None:
        query = query.where(Payment.user_id == user_id)
    return list(await db.scalars(query.order_by(Payment.id).limit(200)))


# ---- Payou: card payments in UAH / RUB (ADR-057) ----


def plan_price(priced: Plan | Term, currency: str) -> Decimal | None:
    """The card price of a plan's base period or of a term in `currency`."""
    return {"UAH": priced.price_uah, "RUB": priced.price_rub}.get(currency)


def payou_methods_for(priced: Plan | Term) -> list[payou.Method]:
    """Payou systems a plan (its base period) or a term can be paid with: switched on, priced in that currency and
    within Payou's limits."""
    if not payou.configured():
        return []
    return [m for m in payou.enabled_methods() if payou.fits(m, plan_price(priced, m.currency))]


async def create_payou_payment(
    db: AsyncSession,
    user_id: int,
    plan_code: str,
    method_code: str,
    now: datetime | None = None,
    days: int | None = None,
) -> Payment:
    """A Payou order and the link to its page. Every opening of a Payou link is a new transaction there (even with the
    same order number, seen live 2026-11-18), so an order is never handed out twice: each "Pay" makes a new one with its
    own number and closes the user's previous open order here. Payou blocks after 3 unpaid orders, hence the hourly
    limit."""
    now = now or _now()
    cfg = payou.config()
    plan, term = await _plan_and_term(db, plan_code, days)
    method = next((m for m in payou_methods_for(term) if m.code == method_code), None)
    if method is None:
        raise PaymentError(
            "This plan cannot be paid this way", code="PAYMENT_METHOD_NOT_AVAILABLE", params={"method": method_code}
        )
    amount = plan_price(term, method.currency)
    assert amount is not None
    open_orders = list(
        await db.scalars(
            select(Payment).where(
                Payment.user_id == user_id,
                Payment.provider == payou.PROVIDER,
                Payment.status == PaymentStatus.PENDING,
            )
        )
    )
    recent = await db.scalar(
        select(func.count()).where(
            Payment.user_id == user_id,
            Payment.provider == payou.PROVIDER,
            Payment.created_at > now - timedelta(hours=1),
        )
    )
    if (recent or 0) >= PAYOU_ORDERS_PER_HOUR:
        raise PaymentError(
            "Too many unpaid card orders, try again later",
            code="TOO_MANY_PAYMENT_ORDERS",
            params={"limit": PAYOU_ORDERS_PER_HOUR},
        )
    for order in open_orders:
        order.status = PaymentStatus.EXPIRED  # a late payment of it is still credited (payou_paid)
    payment = Payment(
        user_id=user_id,
        plan_id=plan.id,
        amount=amount,
        amount_usdt=term.price_usdt,
        days=term.days,
        currency=method.currency,
        provider=payou.PROVIDER,
        method=method.code,
        expires_at=now + timedelta(minutes=get_settings().payou_order_minutes),
    )
    db.add(payment)
    await db.flush()  # the id is the order number
    payment.pay_url = payou.pay_url(
        cfg,
        system=method.code,
        amount=amount,
        order=payou.order_id(payment.id),
        user_id=user_id,
        comment=f"Telebot {plan.name}, {term.days} days",
    )
    audit(
        db, user_id, "payment.create", "payment", payment.id,
        plan=plan.code, amount=str(amount), currency=method.currency, provider=payou.PROVIDER, method=method.code,
        days=term.days,
    )  # fmt: skip
    return payment


async def payou_paid(
    db: AsyncSession, order: str, amount: Any, intid: str | None, raw: dict[str, Any], now: datetime | None = None
) -> Payment | None:
    """Apply a paid Payou order (webhook or status). Credited once; also when the order had already ended here — the
    money is paid. None when the order is not ours or the amount differs (nothing is credited). Caller commits."""
    now = now or _now()
    payment_id = payou.payment_id_of(order)
    if payment_id is None:
        log.warning("Payou order %r is not ours", order)
        return None
    payment = await db.scalar(select(Payment).where(Payment.id == payment_id).with_for_update())
    if payment is None or payment.provider != payou.PROVIDER:
        log.warning("Payou order %r does not match any payment", order)
        return None
    if payment.status == PaymentStatus.PAID:
        return payment  # a repeated notification
    paid = payou.parse_amount(amount)
    if paid is None or paid != payment.amount:
        log.error("Payou order %s paid with another amount: %s (expected %s)", order, amount, payment.amount)
        payment.raw = raw
        return None
    if intid:
        payment.external_id = str(intid)[:64]
    return await _activate(db, payment, raw, now)


async def payou_ended(db: AsyncSession, order: str, raw: dict[str, Any]) -> None:
    """Payou says the order ended unpaid: an open payment is marked expired."""
    payment_id = payou.payment_id_of(order)
    if payment_id is None:
        return
    payment = await db.get(Payment, payment_id)
    if payment is not None and payment.provider == payou.PROVIDER and payment.status == PaymentStatus.PENDING:
        payment.status = PaymentStatus.EXPIRED
        payment.raw = raw


async def sync_payou(
    db: AsyncSession, client: payou.PayouClient, payments: list[Payment], now: datetime | None = None
) -> int:
    """Ask Payou about open orders: paid ones are credited, ended ones marked expired. An order Payou keeps checking
    (a receipt under review) stays open until the poll window ends. Returns the number of newly paid. Caller commits."""
    now = now or _now()
    paid = 0
    for payment in payments:
        if payment.status != PaymentStatus.PENDING or payment.provider != payou.PROVIDER:
            continue
        order = payou.order_id(payment.id)
        overdue = payment.expires_at is not None and payment.expires_at < now - timedelta(minutes=5)
        try:
            answer = await client.status(order)
        except payou.PayouError as exc:  # e.g. the page was never opened, so Payou has no such order
            log.info("Payou status of %s: %s", order, exc)
            if overdue:
                payment.status = PaymentStatus.EXPIRED
            continue
        status = str(answer.get("status", "")).lower()
        if status in PAYOU_PAID:
            paid += await payou_paid(db, order, answer.get("summ"), answer.get("id"), answer, now) is not None
        elif status in PAYOU_ENDED or (overdue and status not in PAYOU_WAITING):
            payment.status = PaymentStatus.EXPIRED
            payment.raw = answer
        elif payment.created_at is not None and payment.created_at < now - POLL_WINDOW:
            payment.status = PaymentStatus.EXPIRED
    return paid
