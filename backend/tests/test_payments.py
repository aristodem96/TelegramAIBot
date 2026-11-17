import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.api.deps import get_throttle
from app.api.v1.billing import get_cryptopay, get_cryptopay_optional
from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import Payment, Plan, Subscription, User
from app.models.enums import PaymentStatus, SubscriptionState
from app.services.auth import Throttle
from app.services.billing.cryptobot import (
    CryptoPayClient,
    CryptoPayError,
    PaymentsUnavailable,
    invoice_url,
    verify_signature,
)
from app.services.billing.payments import PaymentError, create_payment, mark_paid, pending_payments, sync_invoices
from app.services.billing.plans import ensure_default_plans, get_plan
from app.services.billing.subscription import apply_payment, get_entitlement, grant_plan, grant_trial

from tests.test_auth import FakeCounter  # isort: skip

NOW = datetime.now(UTC)
TOKEN = "12345:test-token"


class FakeCryptoPay:
    """The Crypto Pay API on an httpx mock transport: remembers invoices, lets a test pay or expire them."""

    def __init__(self) -> None:
        self.invoices: dict[int, dict] = {}
        self.calls: list[tuple[str, dict]] = []
        self.fail = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        params = json.loads(request.content)
        self.calls.append((method, params))
        assert request.headers["Crypto-Pay-API-Token"] == TOKEN
        if self.fail:
            return httpx.Response(400, json={"ok": False, "error": {"code": 400, "name": "METHOD_FAILED"}})
        if method == "createInvoice":
            invoice_id = 100 + len(self.invoices)
            self.invoices[invoice_id] = {
                "invoice_id": invoice_id, "status": "active", "asset": params["asset"], "amount": params["amount"],
                "payload": params["payload"], "bot_invoice_url": f"https://t.me/CryptoTestnetBot?start=IV{invoice_id}",
            }  # fmt: skip
            return httpx.Response(200, json={"ok": True, "result": self.invoices[invoice_id]})
        if method == "getInvoices":
            ids = [int(i) for i in params["invoice_ids"].split(",")]
            return httpx.Response(
                200, json={"ok": True, "result": {"items": [self.invoices[i] for i in ids if i in self.invoices]}}
            )
        return httpx.Response(404, json={"ok": False})

    def client(self) -> CryptoPayClient:
        return CryptoPayClient(TOKEN, testnet=True, http=httpx.AsyncClient(transport=httpx.MockTransport(self.handler)))

    def pay(self, invoice_id: int, **over) -> dict:
        self.invoices[invoice_id].update(status="paid", **over)
        return self.invoices[invoice_id]


@pytest.fixture
def provider():
    return FakeCryptoPay()


async def make_user(db, email="a@x.io") -> User:
    user = User(email=email)
    db.add(user)
    await db.flush()
    await ensure_default_plans(db)
    return user


# ---- signature and client ----


def test_signature_follows_the_documented_scheme():
    body = b'{"update_type":"invoice_paid"}'
    good = hmac.new(hashlib.sha256(TOKEN.encode()).digest(), body, hashlib.sha256).hexdigest()
    assert verify_signature(TOKEN, body, good)
    assert verify_signature(TOKEN, body, good.upper())
    assert not verify_signature(TOKEN, body + b" ", good)  # the body was changed
    assert not verify_signature("other-token", body, good)
    assert not verify_signature(TOKEN, body, None) and not verify_signature(TOKEN, body, "")


def test_invoice_url_picks_the_available_field():
    assert invoice_url({"bot_invoice_url": "a", "pay_url": "b"}) == "a"
    assert invoice_url({"pay_url": "b"}) == "b"
    assert invoice_url({}) is None


async def test_client_sends_amount_as_string_and_reports_errors(provider):
    client = provider.client()
    invoice = await client.create_invoice(Decimal("15.00"), payload="7", description="Start", expires_in=3600)
    method, params = provider.calls[-1]
    assert method == "createInvoice" and invoice["invoice_id"] == 100
    assert params | {"description": "x"} == {
        "currency_type": "crypto", "asset": "USDT", "amount": "15.00", "description": "x", "payload": "7",
        "expires_in": 3600, "allow_comments": False, "allow_anonymous": False,
    }  # fmt: skip
    assert [i["invoice_id"] for i in await client.get_invoices([100])] == [100]
    assert await client.get_invoices([]) == []
    provider.fail = True
    with pytest.raises(CryptoPayError, match="METHOD_FAILED"):
        await client.get_invoices([100])


async def test_client_accepts_the_old_list_answer():
    def handler(request):
        return httpx.Response(200, json={"ok": True, "result": [{"invoice_id": 1}]})

    client = CryptoPayClient(TOKEN, testnet=False, http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert await client.get_invoices([1]) == [{"invoice_id": 1}]


def test_client_needs_a_token(monkeypatch):
    monkeypatch.setattr(get_settings(), "cryptobot_token", None)
    with pytest.raises(PaymentsUnavailable):
        CryptoPayClient.from_settings()


# ---- what paying does to the subscription ----


async def plans_and_sub(db, plan, days_left, *, trial=False, email="a@x.io"):
    user = await make_user(db, email)
    sub = Subscription(
        user_id=user.id, plan_id=(await get_plan(db, plan)).id, started_at=NOW,
        active_until=NOW + timedelta(days=days_left), is_trial=trial,
    )  # fmt: skip
    db.add(sub)
    await db.flush()
    return sub, await get_plan(db, "start"), await get_plan(db, "pro")


async def test_payment_extends_the_same_plan_from_its_end(db):
    sub, start, _ = await plans_and_sub(db, "start", 10)
    until, credited = apply_payment(sub, start, start, NOW)
    assert (until, credited) == (NOW + timedelta(days=40), 0.0)


async def test_payment_after_the_end_or_in_a_trial_starts_now(db):
    for i, (plan, days, trial) in enumerate((("start", -1, False), ("start", 2, True))):
        sub, start, pro = await plans_and_sub(db, plan, days, trial=trial, email=f"u{i}@x.io")
        assert apply_payment(sub, start, pro, NOW) == (NOW + timedelta(days=30), 0.0)
    assert apply_payment(None, None, pro, NOW) == (NOW + timedelta(days=30), 0.0)


async def test_another_plan_starts_now_and_converts_the_rest_by_price(db):
    sub, start, pro = await plans_and_sub(db, "start", 10)  # 10 of 30 days of Start (15) left = 5 USDT
    until, credited = apply_payment(sub, start, pro, NOW)  # 5 USDT = 5 / 39 * 30 days of Pro
    assert credited == pytest.approx(3.85, abs=0.01)
    assert (until - NOW).total_seconds() / 86400 == pytest.approx(33.85, abs=0.01)
    pro_sub = Subscription(user_id=1, plan_id=pro.id, started_at=NOW, active_until=NOW + timedelta(days=20))
    until, credited = apply_payment(pro_sub, pro, start, NOW)  # downgrade: 26 USDT = 52 days of Start
    assert credited == pytest.approx(52.0, abs=0.01)
    assert (until - NOW).total_seconds() / 86400 == pytest.approx(82.0, abs=0.01)


# ---- invoice and confirmation ----


async def test_create_payment_makes_one_invoice_and_reuses_it(db, provider):
    user = await make_user(db)
    payment = await create_payment(db, provider.client(), user.id, "pro", NOW)
    assert (payment.amount, payment.currency, payment.status) == (Decimal("39.00"), "USDT", PaymentStatus.PENDING)
    assert payment.invoice_id == 100 and payment.pay_url.endswith("IV100")
    assert provider.calls[0][1]["payload"] == str(payment.id) and provider.calls[0][1]["expires_in"] == 3600
    assert payment.expires_at == NOW + timedelta(hours=1)
    again = await create_payment(db, provider.client(), user.id, "pro", NOW + timedelta(minutes=10))
    assert again.id == payment.id and len(provider.calls) == 1  # the same open invoice
    other = await create_payment(db, provider.client(), user.id, "start", NOW)
    assert other.id != payment.id
    later = await create_payment(db, provider.client(), user.id, "pro", NOW + timedelta(minutes=58))  # about to expire
    assert later.id != payment.id


async def test_unknown_or_hidden_plan_is_refused(db, provider):
    user = await make_user(db)
    with pytest.raises(PaymentError) as err:
        await create_payment(db, provider.client(), user.id, "gold")
    assert err.value.code == "PLAN_NOT_FOUND"
    (await get_plan(db, "business")).is_active = False
    with pytest.raises(PaymentError):
        await create_payment(db, provider.client(), user.id, "business")
    assert provider.calls == []


async def test_failed_invoice_creation_leaves_no_payment_behind(db, provider):
    user = await make_user(db)
    provider.fail = True
    with pytest.raises(CryptoPayError):
        await create_payment(db, provider.client(), user.id, "pro")
    # the half-made row has no invoice: it is never polled, and a retry makes a new one
    assert all(p.invoice_id is None for p in await db.scalars(select(Payment)))


async def test_paid_invoice_activates_the_plan_once(db, provider):
    user = await make_user(db)
    await grant_trial(db, user.id, NOW)
    payment = await create_payment(db, provider.client(), user.id, "pro", NOW)
    invoice = provider.pay(payment.invoice_id)
    first = await mark_paid(db, invoice, NOW)
    assert first and first.status == PaymentStatus.PAID and first.paid_at == NOW
    sub = await db.scalar(select(Subscription).where(Subscription.user_id == user.id))
    assert (sub.is_trial, sub.active_until) == (False, NOW + timedelta(days=30))
    assert first.applied_until == sub.active_until
    ent = await get_entitlement(db, user.id, NOW + timedelta(days=1))
    assert (ent.plan.code, ent.state) == ("pro", SubscriptionState.ACTIVE)
    await mark_paid(db, invoice, NOW + timedelta(minutes=5))  # webhook retry or polling: nothing changes
    await db.refresh(sub)
    assert sub.active_until == NOW + timedelta(days=30)


async def test_payment_for_a_user_without_subscription_creates_one(db, provider):
    user = await make_user(db)
    payment = await create_payment(db, provider.client(), user.id, "start", NOW)
    await mark_paid(db, provider.pay(payment.invoice_id), NOW)
    ent = await get_entitlement(db, user.id, NOW + timedelta(days=1))
    assert (ent.plan.code, ent.state) == ("start", SubscriptionState.ACTIVE)


async def test_second_payment_of_the_same_plan_adds_a_period(db, provider):
    user = await make_user(db)
    await grant_plan(db, user.id, "pro", 30, NOW)
    payment = await create_payment(db, provider.client(), user.id, "pro", NOW)
    await mark_paid(db, provider.pay(payment.invoice_id), NOW + timedelta(days=5))
    sub = await db.scalar(select(Subscription).where(Subscription.user_id == user.id))
    assert sub.active_until == NOW + timedelta(days=60)


@pytest.mark.parametrize(
    "change",
    [{"amount": "14.00"}, {"asset": "TON"}, {"payload": "99999"}, {"payload": "abc"}, {"invoice_id": 555}],
)
async def test_mismatching_invoice_activates_nothing(db, provider, change):
    user = await make_user(db)
    payment = await create_payment(db, provider.client(), user.id, "start", NOW)
    invoice = dict(provider.pay(payment.invoice_id)) | change
    assert await mark_paid(db, invoice, NOW) is None
    await db.refresh(payment)
    assert payment.status == PaymentStatus.PENDING
    assert await db.scalar(select(Subscription).where(Subscription.user_id == user.id)) is None


async def test_sync_pays_and_expires(db, provider):
    user = await make_user(db)
    paid = await create_payment(db, provider.client(), user.id, "start", NOW)
    gone = await create_payment(db, provider.client(), user.id, "pro", NOW)
    waiting = await create_payment(db, provider.client(), user.id, "business", NOW)
    provider.pay(paid.invoice_id)
    provider.invoices[gone.invoice_id]["status"] = "expired"
    pending = await pending_payments(db, NOW)
    assert len(pending) == 3
    assert await sync_invoices(db, provider.client(), pending, NOW) == 1
    assert (paid.status, gone.status, waiting.status) == (
        PaymentStatus.PAID,
        PaymentStatus.EXPIRED,
        PaymentStatus.PENDING,
    )
    assert [p.id for p in await pending_payments(db, NOW)] == [waiting.id]
    assert await sync_invoices(db, provider.client(), [waiting], NOW + timedelta(hours=2)) == 0
    assert waiting.status == PaymentStatus.EXPIRED  # past its time even if the provider still says active


# ---- the API ----


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def api(db, provider, monkeypatch):
    # tests below that need "no token" use `monkeypatch` too, so the setting never leaks into other tests
    monkeypatch.setattr(get_settings(), "cryptobot_token", SecretStr(TOKEN))
    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_throttle] = lambda: Throttle(FakeCounter())
    app.dependency_overrides[get_cryptopay] = provider.client
    app.dependency_overrides[get_cryptopay_optional] = provider.client
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        client.app = app
        yield client


def signed(body: dict, token: str = TOKEN) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps(body).encode()
    sig = hmac.new(hashlib.sha256(token.encode()).digest(), raw, hashlib.sha256).hexdigest()
    return raw, {"crypto-pay-api-signature": sig, "content-type": "application/json"}


def paid_update(invoice: dict) -> dict:
    return {"update_id": 1, "update_type": "invoice_paid", "request_date": "2026-11-07T10:00:00Z", "payload": invoice}


async def test_checkout_returns_a_link_and_lists_the_payment(api, db, provider):
    user = await make_user(db)
    await db.commit()
    r = await api.post("/api/v1/billing/checkout", json={"plan_code": "pro"}, headers=auth(user))
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["plan_code"], body["amount"], body["status"]) == ("pro", 39.0, "pending")
    assert body["pay_url"].startswith("https://t.me/CryptoTestnetBot")
    history = (await api.get("/api/v1/billing/payments", headers=auth(user))).json()
    assert [p["id"] for p in history] == [body["id"]]
    assert (
        await api.post("/api/v1/billing/checkout", json={"plan_code": "gold"}, headers=auth(user))
    ).status_code == 422


async def test_checkout_needs_a_token_and_login(api, db, monkeypatch):
    user = await make_user(db)
    await db.commit()
    assert (await api.post("/api/v1/billing/checkout", json={"plan_code": "pro"})).status_code == 401
    del api.app.dependency_overrides[get_cryptopay]
    del api.app.dependency_overrides[get_cryptopay_optional]
    monkeypatch.setattr(get_settings(), "cryptobot_token", None)
    r = await api.post("/api/v1/billing/checkout", json={"plan_code": "pro"}, headers=auth(user))
    assert r.status_code == 409 and r.json()["code"] == "PAYMENTS_UNAVAILABLE"


async def test_someone_elses_payment_is_a_404(api, db, provider):
    a, b = await make_user(db), await make_user(db, "b@x.io")
    payment = await create_payment(db, provider.client(), a.id, "pro")
    await db.commit()
    assert (await api.get(f"/api/v1/billing/payments/{payment.id}", headers=auth(b))).status_code == 404


async def test_webhook_activates_once_and_rejects_bad_signatures(api, db, provider):
    user = await make_user(db)
    payment = await create_payment(db, provider.client(), user.id, "pro")
    await db.commit()
    raw, headers = signed(paid_update(provider.pay(payment.invoice_id)))
    bad = await api.post(
        "/api/v1/billing/webhook/cryptobot", content=raw, headers=headers | {"crypto-pay-api-signature": "00"}
    )
    assert bad.status_code == 400 and bad.json()["code"] == "INVALID_SIGNATURE"
    unsigned = await api.post("/api/v1/billing/webhook/cryptobot", content=raw)
    assert unsigned.status_code == 400
    forged_raw, forged = signed(paid_update(provider.invoices[payment.invoice_id]), token="attacker-token")
    assert (await api.post("/api/v1/billing/webhook/cryptobot", content=forged_raw, headers=forged)).status_code == 400
    await db.refresh(payment)
    assert payment.status == PaymentStatus.PENDING  # nothing happened yet

    for _ in range(2):  # the provider retries: the same result both times
        ok = await api.post("/api/v1/billing/webhook/cryptobot", content=raw, headers=headers)
        assert ok.status_code == 200 and ok.json() == {"ok": True}
    sub = await db.scalar(select(Subscription).where(Subscription.user_id == user.id))
    assert (await db.get(Plan, sub.plan_id)).code == "pro"
    assert abs((sub.active_until - datetime.now(UTC)) - timedelta(days=30)) < timedelta(seconds=30)


async def test_webhook_ignores_other_updates_and_needs_a_token(api, db, provider, monkeypatch):
    raw, headers = signed({"update_type": "something_else", "payload": {}})
    assert (await api.post("/api/v1/billing/webhook/cryptobot", content=raw, headers=headers)).status_code == 200
    monkeypatch.setattr(get_settings(), "cryptobot_token", None)
    assert (await api.post("/api/v1/billing/webhook/cryptobot", content=raw, headers=headers)).status_code == 409


async def test_polling_a_payment_activates_it_without_the_webhook(api, db, provider):
    user = await make_user(db)
    payment = await create_payment(db, provider.client(), user.id, "start")
    await db.commit()
    first = (await api.get(f"/api/v1/billing/payments/{payment.id}", headers=auth(user))).json()
    assert first["status"] == "pending"
    provider.pay(payment.invoice_id)
    second = (await api.get(f"/api/v1/billing/payments/{payment.id}", headers=auth(user))).json()
    assert second["status"] == "paid" and second["applied_until"] is not None
    sub = (await api.get("/api/v1/billing/subscription", headers=auth(user))).json()
    assert sub["state"] == "active" and sub["plan"]["code"] == "start"


async def test_polling_survives_a_provider_outage(api, db, provider):
    user = await make_user(db)
    payment = await create_payment(db, provider.client(), user.id, "start")
    await db.commit()
    provider.fail = True
    r = await api.get(f"/api/v1/billing/payments/{payment.id}", headers=auth(user))
    assert r.status_code == 200 and r.json()["status"] == "pending"
