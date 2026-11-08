import json
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select

from app.api.billing_views import payment_out, subscription_out
from app.api.deps import CurrentUser, Db, Paging, get_owned_or_404, get_throttle
from app.api.errors import ApiError
from app.core.config import get_settings
from app.models import Payment
from app.models.enums import PaymentStatus
from app.schemas.billing import CheckoutIn, PaymentOut, PlanOut, SubscriptionOut
from app.services.auth import Throttle
from app.services.billing import payments as payment_service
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
        return CryptoPayClient.from_settings()
    except PaymentsUnavailable:
        return None


Pay = Annotated[CryptoPayClient, Depends(get_cryptopay)]
MaybePay = Annotated[CryptoPayClient | None, Depends(get_cryptopay_optional)]


@router.get("/plans")
async def plans(db: Db) -> list[PlanOut]:
    """Tariffs the user can choose from, the cheapest first. Public: the landing page shows the prices (ADR-032)."""
    return [PlanOut.model_validate(p) for p in await list_plans(db)]


@router.get("/subscription")
async def subscription(user: CurrentUser, db: Db) -> SubscriptionOut:
    """Current plan and state (trial / active / grace / expired) with the usage of every limit."""
    return await subscription_out(db, user.id)


@router.post("/checkout", status_code=201)
async def checkout(
    body: CheckoutIn, user: CurrentUser, db: Db, pay: Pay, throttle: Annotated[Throttle, Depends(get_throttle)]
) -> PaymentOut:
    """An invoice in @CryptoBot (USDT) for the plan: open `pay_url`, then poll `GET /billing/payments/{id}`. The
    subscription changes when the payment is confirmed. 422 `PLAN_NOT_FOUND`; 409 `PAYMENTS_UNAVAILABLE`."""
    key = f"throttle:checkout:{user.id}"
    await throttle.check(key, CHECKOUTS_PER_HOUR)
    payment = await payment_service.create_payment(db, pay, user.id, body.plan_code)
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
async def get_payment(payment_id: int, user: CurrentUser, db: Db, pay: MaybePay) -> PaymentOut:
    """One payment. An unpaid one is checked with Crypto Pay first, so the panel sees the payment even if the webhook
    has not arrived."""
    payment = await get_owned_or_404(db, Payment, payment_id, user.id)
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
