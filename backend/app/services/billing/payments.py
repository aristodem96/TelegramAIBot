"""Paying for a plan: invoice, confirmation (webhook or polling), activation (ADR-026)."""

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Payment, Plan, Subscription
from app.models.enums import PaymentStatus
from app.services.billing.cryptobot import ASSET, CryptoPayClient, invoice_url
from app.services.billing.plans import ensure_default_plans, get_plan
from app.services.billing.subscription import apply_payment
from app.services.errors import ServiceError
from app.services.events import audit

log = logging.getLogger(__name__)

POLL_WINDOW = timedelta(days=2)  # unpaid invoices older than this are not asked about any more


class PaymentError(ServiceError):
    code = "PAYMENT_ERROR"


def _now() -> datetime:
    return datetime.now(UTC)


async def create_payment(
    db: AsyncSession, client: CryptoPayClient, user_id: int, plan_code: str, now: datetime | None = None
) -> Payment:
    """An invoice for the plan. A still valid unpaid invoice for the same plan is returned instead of a new one."""
    now = now or _now()
    await ensure_default_plans(db)
    plan = await get_plan(db, plan_code)
    if plan is None or not plan.is_active:
        raise PaymentError("This plan is not available", code="PLAN_NOT_FOUND", params={"plan": plan_code})
    open_payment = await db.scalar(
        select(Payment).where(
            Payment.user_id == user_id,
            Payment.plan_id == plan.id,
            Payment.status == PaymentStatus.PENDING,
            Payment.expires_at > now + timedelta(minutes=5),
            Payment.pay_url.is_not(None),
        )
    )
    if open_payment is not None and open_payment.amount == plan.price_usdt:
        return open_payment
    payment = Payment(user_id=user_id, plan_id=plan.id, amount=plan.price_usdt, currency=ASSET)
    db.add(payment)
    await db.flush()  # the id goes into the invoice payload
    minutes = get_settings().cryptobot_invoice_minutes
    invoice = await client.create_invoice(
        plan.price_usdt,
        payload=str(payment.id),
        description=f"{plan.name}, {plan.period_days} days",
        expires_in=minutes * 60,
    )
    payment.invoice_id = int(invoice["invoice_id"])
    payment.pay_url = invoice_url(invoice)
    payment.expires_at = now + timedelta(minutes=minutes)
    payment.raw = invoice
    audit(db, user_id, "payment.create", "payment", payment.id, plan=plan.code, amount=str(plan.price_usdt))
    return payment


async def _locked_subscription(db: AsyncSession, user_id: int) -> Subscription | None:
    return await db.scalar(select(Subscription).where(Subscription.user_id == user_id).with_for_update())


async def mark_paid(db: AsyncSession, invoice: dict[str, Any], now: datetime | None = None) -> Payment | None:
    """Apply a paid invoice. Safe to repeat (webhook retries, polling): the payment is activated once.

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
    plan = await db.get(Plan, payment.plan_id)
    assert plan is not None
    sub = await _locked_subscription(db, payment.user_id)
    old_plan = await db.get(Plan, sub.plan_id) if sub else None
    until, credited = apply_payment(sub, old_plan, plan, now)
    if sub is None:
        sub = Subscription(user_id=payment.user_id, plan_id=plan.id, started_at=now, active_until=until)
        db.add(sub)
    else:
        if sub.is_trial or sub.plan_id != plan.id or sub.active_until <= now:
            sub.started_at = now
        sub.plan_id, sub.is_trial, sub.active_until = plan.id, False, until
    payment.status = PaymentStatus.PAID
    payment.paid_at = now
    payment.applied_until = until
    payment.credited_days = Decimal(str(credited))
    payment.raw = invoice
    audit(db, payment.user_id, "payment.paid", "payment", payment.id, plan=plan.code, until=until.isoformat())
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


async def pending_payments(db: AsyncSession, now: datetime | None = None, user_id: int | None = None) -> list[Payment]:
    now = now or _now()
    query = select(Payment).where(
        Payment.status == PaymentStatus.PENDING, Payment.invoice_id.is_not(None), Payment.created_at > now - POLL_WINDOW
    )
    if user_id is not None:
        query = query.where(Payment.user_id == user_id)
    return list(await db.scalars(query.order_by(Payment.id).limit(200)))
