import json
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import select

from app.api.billing_views import payment_out, plan_out, subscription_out
from app.api.deps import CurrentUser, Db, Paging, get_owned_or_404, get_throttle
from app.api.errors import ApiError
from app.core.config import get_settings
from app.models import Payment
from app.models.enums import PaymentStatus
from app.schemas.billing import CheckoutIn, PaymentOut, PlanOut, SubscriptionOut
from app.services.auth import Throttle
from app.services.billing import payments as payment_service
from app.services.billing import payou
from app.services.billing.cryptobot import (
    SIGNATURE_HEADER,
    CryptoPayClient,
    CryptoPayError,
    PaymentsUnavailable,
    verify_signature,
)
from app.services.billing.plans import list_plans

log = logging.getLogger(__name__)
router = APIRouter(prefix="/billing", tags=["billing"])

CHECKOUTS_PER_HOUR = 20


def get_cryptopay() -> CryptoPayClient:
    """The Crypto Pay client; 409 `PAYMENTS_UNAVAILABLE` when no token is configured. Replaced in tests."""
    return CryptoPayClient.from_settings()


def get_cryptopay_optional() -> CryptoPayClient | None:
    try:
        return get_cryptopay()
    except PaymentsUnavailable:
        return None


def get_payou_optional() -> payou.PayouClient | None:
    """The Payou status client, or None when card payments are not configured. Replaced in tests."""
    try:
        return payou.PayouClient.from_settings()
    except PaymentsUnavailable:
        return None


MaybePay = Annotated[CryptoPayClient | None, Depends(get_cryptopay_optional)]
MaybePayou = Annotated[payou.PayouClient | None, Depends(get_payou_optional)]


@router.get("/plans")
async def plans(db: Db) -> list[PlanOut]:
    """Tariffs the user can choose from, the cheapest first. Public: the landing page shows the prices (ADR-032)."""
    return [await plan_out(db, p) for p in await list_plans(db)]


@router.get("/subscription")
async def subscription(user: CurrentUser, db: Db) -> SubscriptionOut:
    """Current plan and state (trial / active / grace / expired) with the usage of every limit."""
    return await subscription_out(db, user.id)


@router.post("/checkout", status_code=201)
async def checkout(
    body: CheckoutIn, user: CurrentUser, db: Db, pay: MaybePay, throttle: Annotated[Throttle, Depends(get_throttle)]
) -> PaymentOut:
    """An invoice for the plan: in @CryptoBot (USDT, `method` = `cryptobot`) or a Payou order paid by card on the
    Payou page (`method` = a system from the plan's `card_methods`, ADR-057). Open `pay_url`, then poll
    `GET /billing/payments/{id}`; the subscription changes when the payment is confirmed. 422 `PLAN_NOT_FOUND` /
    `PAYMENT_METHOD_NOT_AVAILABLE` / `TOO_MANY_PAYMENT_ORDERS` / `TERM_NOT_FOUND`; 409 `PAYMENTS_UNAVAILABLE`.
    `days` — the term (7 / 30 / 365, ADR-058); empty = the plan's base period."""
    key = f"throttle:checkout:{user.id}"
    await throttle.check(key, CHECKOUTS_PER_HOUR)
    if body.method == "cryptobot":
        if pay is None:
            raise PaymentsUnavailable("Payments are not configured")
        payment = await payment_service.create_payment(db, pay, user.id, body.plan_code, days=body.days)
    else:
        payment = await payment_service.create_payou_payment(db, user.id, body.plan_code, body.method, days=body.days)
    await throttle.hit(key, 3600)
    await db.commit()
    return await payment_out(db, payment)


@router.get("/payments")
async def payments(user: CurrentUser, db: Db, paging: Paging) -> list[PaymentOut]:
    """Payment history, the newest first."""
    rows = await db.scalars(
        select(Payment)
        .where(Payment.user_id == user.id)
        .order_by(Payment.id.desc())
        .limit(paging.limit)
        .offset(paging.offset)
    )
    return [await payment_out(db, p) for p in rows]


@router.get("/payments/{payment_id}")
async def get_payment(
    payment_id: int, user: CurrentUser, db: Db, pay: MaybePay, payou_client: MaybePayou
) -> PaymentOut:
    """One payment. An unpaid one is checked with the provider first, so the panel sees the payment even if the
    webhook has not arrived."""
    payment = await get_owned_or_404(db, Payment, payment_id, user.id)
    if payment.provider == payou.PROVIDER:
        if payou_client is not None and payment.status == PaymentStatus.PENDING:
            try:
                await payment_service.sync_payou(db, payou_client, [payment])
                await db.commit()
            except CryptoPayError as exc:
                log.info("Could not refresh payment %s: %s", payment_id, exc)
        return await payment_out(db, payment)
    if pay is not None and payment.status == PaymentStatus.PENDING and payment.invoice_id:
        try:
            await payment_service.sync_invoices(db, pay, [payment])
            await db.commit()
        except CryptoPayError as exc:  # the provider is down: show what we have
            log.info("Could not refresh payment %s: %s", payment_id, exc)
    return await payment_out(db, payment)


@router.post("/webhook/cryptobot", include_in_schema=False)
async def cryptobot_webhook(request: Request, db: Db) -> dict[str, bool]:
    """Crypto Pay notifications (`invoice_paid`). The signature is checked on the raw body; a repeated notification
    changes nothing."""
    token = get_settings().cryptobot_token
    if token is None or not token.get_secret_value():
        raise ApiError(409, "PAYMENTS_UNAVAILABLE", "Payments are not configured")
    body = await request.body()
    if not verify_signature(token.get_secret_value(), body, request.headers.get(SIGNATURE_HEADER)):
        raise ApiError(400, "INVALID_SIGNATURE", "Invalid signature")
    try:
        update = json.loads(body)
    except ValueError as exc:
        raise ApiError(400, "BAD_REQUEST", "Invalid body") from exc
    if update.get("update_type") == "invoice_paid" and isinstance(update.get("payload"), dict):
        await payment_service.mark_paid(db, update["payload"])
        await db.commit()
    return {"ok": True}


@router.post("/webhook/payou", include_in_schema=False, response_class=PlainTextResponse)
async def payou_webhook(request: Request, db: Db) -> PlainTextResponse:
    """Payou notifications (ADR-057): a form with AMOUNT, status, intid, SIGN, MERCHANT_ORDER_ID, signed with the
    secret word. Payou expects `{order}|success` when the notification is taken, `{order}|error` otherwise."""
    try:
        cfg = payou.config()
    except PaymentsUnavailable as exc:
        raise ApiError(409, "PAYMENTS_UNAVAILABLE", "Card payments are not configured") from exc
    form = {k: str(v) for k, v in (await request.form()).items()}
    order = form.get("MERCHANT_ORDER_ID", "")
    if not payou.verify_webhook(cfg, form):
        log.warning("Payou webhook with a wrong signature, order %r", order)
        return PlainTextResponse(f"{order}|error")
    status = form.get("status", "").lower()
    raw = {k: v for k, v in form.items() if k != "SIGN"}
    if status in payment_service.PAYOU_PAID:
        payment = await payment_service.payou_paid(db, order, form.get("AMOUNT"), form.get("intid"), raw)
        await db.commit()
        return PlainTextResponse(f"{order}|{'success' if payment is not None else 'error'}")
    if status in payment_service.PAYOU_ENDED:
        await payment_service.payou_ended(db, order, raw)
        await db.commit()
    log.info("Payou webhook: order %s, status %r", order, status)
    return PlainTextResponse(f"{order}|success")
