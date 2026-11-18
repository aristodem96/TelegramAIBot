"""Payou card payments (ADR-057): signatures, orders, webhook, status polling, prices in the admin area."""

import hashlib
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.api.deps import get_throttle
from app.api.v1.billing import get_cryptopay, get_cryptopay_optional, get_payou_optional
from app.core.config import get_settings
from app.db.session import get_db
from app.main import create_app
from app.models import Payment, Plan, Subscription
from app.models.enums import PaymentStatus, UserRole
from app.services.auth import Throttle
from app.services.billing import payou
from app.services.billing.payments import (
    PaymentError,
    create_payou_payment,
    payou_methods_for,
    payou_paid,
    pending_payments,
    sync_payou,
)
from app.services.billing.plans import get_plan

from tests.test_auth import FakeCounter  # isort: skip
from tests.test_payments import FakeCryptoPay, auth, make_user  # isort: skip

NOW = datetime.now(UTC)
MERCHANT, PASSWORD, SECRET = "77", "pass-word", "secret-word"


def md5(value: str) -> str:
    return hashlib.md5(value.encode()).hexdigest()


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "payou_merchant_id", MERCHANT)
    monkeypatch.setattr(s, "payou_password", SecretStr(PASSWORD))
    monkeypatch.setattr(s, "payou_secret", SecretStr(SECRET))
    monkeypatch.setattr(s, "payou_methods", "Insi_MoneyUAH,card_ru_rand_card,card_ru_rand_sbp,MoneyRUB_prm_qr")
    monkeypatch.setattr(s, "public_url", "https://telebot.my")


async def priced(db, code="pro", uah="1899", rub="3890") -> Plan:
    plan = await get_plan(db, code)
    plan.price_uah = Decimal(uah) if uah else None
    plan.price_rub = Decimal(rub) if rub else None
    await db.flush()
    return plan


class FakePayou:
    """Payou's status API on an httpx mock transport."""

    def __init__(self) -> None:
        self.orders: dict[str, dict] = {}
        self.calls: list[dict] = []
        self.fail = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        self.calls.append(params)
        assert request.url.path == "/api/status2/"
        assert params["hash"] == md5(f"{MERCHANT}:{PASSWORD}:{params['order_id']}")
        if self.fail:
            return httpx.Response(502, text="Bad gateway")
        order = self.orders.get(params["order_id"])
        if order is None:
            return httpx.Response(404, json={"status": "error", "message": "Order not found"})
        return httpx.Response(200, json=order)

    def client(self) -> payou.PayouClient:
        return payou.PayouClient(payou.config(), http=httpx.AsyncClient(transport=httpx.MockTransport(self.handler)))

    def set(self, payment: Payment, status: str, summ: str | None = None) -> None:
        order = payou.order_id(payment.id)
        self.orders[order] = {
            "id": "900" + str(payment.id), "order_id": order, "status": status,
            "paysys": payment.method, "summ": summ or payou.money(payment.amount),
        }  # fmt: skip


# ---- signatures and the link ----


def test_signatures_follow_payou_docs():
    cfg = payou.config()
    assert payou.payment_hash(cfg, "1899.00", "Insi_MoneyUAH", "TB5") == md5(
        f"{MERCHANT}:1899.00:{PASSWORD}:Insi_MoneyUAH:TB5"
    )
    assert payou.status_hash(cfg, "TB5") == md5(f"{MERCHANT}:{PASSWORD}:TB5")
    form = {"AMOUNT": "1899.00", "status": "success", "intid": "123", "MERCHANT_ORDER_ID": "TB5"}
    form["SIGN"] = md5(f"{MERCHANT}:1899.00:{SECRET}:success:123:TB5")
    assert payou.verify_webhook(cfg, form)
    assert payou.verify_webhook(cfg, form | {"SIGN": form["SIGN"].upper()})
    assert not payou.verify_webhook(cfg, form | {"AMOUNT": "1.00"})  # the amount was changed
    assert not payou.verify_webhook(cfg, form | {"SIGN": ""})


def test_order_ids_and_amounts():
    assert payou.order_id(42) == "TB42" and payou.payment_id_of("TB42") == 42
    assert payou.payment_id_of("42") is None and payou.payment_id_of("TBx") is None
    assert payou.money(Decimal("1899")) == "1899.00" and payou.money(Decimal("15.5")) == "15.50"
    assert payou.parse_amount("1899") == payou.parse_amount("1899.00") == Decimal("1899")
    assert payou.parse_amount("abc") is None


def test_pay_link_carries_signed_params_and_no_email():
    url = payou.pay_url(
        payou.config(), system="Insi_MoneyUAH", amount=Decimal("1899"), order="TB7", user_id=3, comment="Telebot Pro"
    )
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://payou.pro/sci/v1/"
    q = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert q == {
        "id": MERCHANT, "sistems": "Insi_MoneyUAH", "summ": "1899.00", "order_id": "TB7",
        "hash": md5(f"{MERCHANT}:1899.00:{PASSWORD}:Insi_MoneyUAH:TB7"),
        "user_code": "3", "user_email": "u3@telebot.my", "Coment": "Telebot Pro",
    }  # fmt: skip


def test_payou_is_off_without_all_keys(monkeypatch):
    assert payou.configured()
    monkeypatch.setattr(get_settings(), "payou_password", None)
    assert not payou.configured()


# ---- which ways a plan can be paid ----


async def test_methods_follow_prices_and_payou_limits(db):
    await make_user(db)
    start = await priced(db, "start", uah="749", rub="1490")
    business = await priced(db, "business", uah="4799", rub="9990")
    pro = await priced(db, "pro", uah=None, rub="3890")
    assert [m.code for m in payou_methods_for(start)] == ["Insi_MoneyUAH", "card_ru_rand_card"]  # SBP from 5000 ₽
    assert [m.code for m in payou_methods_for(business)] == [
        "Insi_MoneyUAH", "card_ru_rand_card", "card_ru_rand_sbp", "MoneyRUB_prm_qr",
    ]  # fmt: skip
    assert [m.code for m in payou_methods_for(pro)] == ["card_ru_rand_card"]  # no UAH price, not sold in UAH
    small = await priced(db, "start", uah="300", rub=None)
    assert payou_methods_for(small) == []  # below Payou's 500 UAH


# ---- orders ----


async def test_every_pay_is_a_new_order_one_open_and_limited(db):
    now = datetime.now(UTC)  # created_at is set by the database clock, the hour window counts from it
    user = await make_user(db)
    await priced(db)
    first = await create_payou_payment(db, user.id, "pro", "Insi_MoneyUAH", now)
    assert (first.provider, first.method, first.currency, first.amount, first.amount_usdt) == (
        "payou", "Insi_MoneyUAH", "UAH", Decimal("1899"), Decimal("39"),
    )  # fmt: skip
    assert "order_id=TB" in first.pay_url
    again = await create_payou_payment(db, user.id, "pro", "Insi_MoneyUAH", now)  # opening a link is a new transaction
    assert again.id != first.id and first.status == PaymentStatus.EXPIRED  # so never the same order twice
    second = await create_payou_payment(db, user.id, "pro", "card_ru_rand_card", now)
    assert (second.currency, second.amount) == ("RUB", Decimal("3890"))
    assert again.status == PaymentStatus.EXPIRED  # one open order at a time
    with pytest.raises(PaymentError) as err:
        await create_payou_payment(db, user.id, "pro", "card_ru_rand_card", now)
    assert err.value.code == "TOO_MANY_PAYMENT_ORDERS"
    # an hour later it is fine again
    later = await create_payou_payment(db, user.id, "pro", "card_ru_rand_card", now + timedelta(hours=1, minutes=1))
    assert later.status == PaymentStatus.PENDING


async def test_order_needs_a_fitting_method(db):
    user = await make_user(db)
    await priced(db)
    for method in ("card_ru_rand_sbp", "MoneyUAH_PAd", "nope"):  # below 5000 ₽ / switched off / unknown
        with pytest.raises(PaymentError) as err:
            await create_payou_payment(db, user.id, "pro", method, NOW)
        assert err.value.code == "PAYMENT_METHOD_NOT_AVAILABLE"


async def test_paid_order_activates_the_plan_once_even_after_it_expired_here(db):
    user = await make_user(db)
    await priced(db)
    payment = await create_payou_payment(db, user.id, "pro", "Insi_MoneyUAH", NOW)
    payment.status = PaymentStatus.EXPIRED  # the user opened another order meanwhile
    order = payou.order_id(payment.id)
    assert await payou_paid(db, order, "1899.00", "555", {"status": "success"}, NOW) is payment
    sub = await db.scalar(select(Subscription).where(Subscription.user_id == user.id))
    assert payment.status == PaymentStatus.PAID and payment.external_id == "555"
    assert sub.plan_id == payment.plan_id and not sub.is_trial
    until = sub.active_until
    assert await payou_paid(db, order, "1899.00", "555", {}, NOW) is payment  # repeated
    assert sub.active_until == until


async def test_wrong_amount_or_foreign_order_activates_nothing(db):
    user = await make_user(db)
    await priced(db)
    payment = await create_payou_payment(db, user.id, "pro", "Insi_MoneyUAH", NOW)
    assert await payou_paid(db, payou.order_id(payment.id), "1000.00", "1", {}, NOW) is None
    assert await payou_paid(db, "TB999999", "1899.00", "1", {}, NOW) is None
    assert await payou_paid(db, "ORDER_1", "1899.00", "1", {}, NOW) is None
    assert payment.status == PaymentStatus.PENDING


async def test_status_poll_pays_ends_and_keeps_checked_orders(db):
    user = await make_user(db)
    await priced(db)
    fake = FakePayou()
    paid = await create_payou_payment(db, user.id, "pro", "Insi_MoneyUAH", NOW)
    fake.set(paid, "2")  # status2 answers with numbers: 0 created, 2 paid, 3 cancelled
    assert await sync_payou(db, fake.client(), [paid], NOW) == 1 and paid.status == PaymentStatus.PAID

    other = await make_user(db, "b@x.io")
    cancelled = await create_payou_payment(db, other.id, "pro", "Insi_MoneyUAH", NOW)
    fake.set(cancelled, "3")
    await sync_payou(db, fake.client(), [cancelled], NOW)
    assert cancelled.status == PaymentStatus.EXPIRED

    third = await make_user(db, "c@x.io")
    checked = await create_payou_payment(db, third.id, "pro", "Insi_MoneyUAH", NOW)
    fake.set(checked, "0")  # created, waiting for the card: stays open after our timer until Payou ends it
    await sync_payou(db, fake.client(), [checked], NOW + timedelta(hours=3))
    assert checked.status == PaymentStatus.PENDING

    fourth = await make_user(db, "d@x.io")  # a new order of the same user would close `checked`
    never_opened = await create_payou_payment(db, fourth.id, "pro", "card_ru_rand_card", NOW)
    await sync_payou(db, fake.client(), [never_opened], NOW)  # Payou has no such order yet
    assert never_opened.status == PaymentStatus.PENDING
    await sync_payou(db, fake.client(), [never_opened], NOW + timedelta(hours=1))
    assert never_opened.status == PaymentStatus.EXPIRED
    await db.flush()
    waiting = await pending_payments(db, NOW, provider="payou")
    assert [p.id for p in waiting] == [checked.id]
    assert await pending_payments(db, NOW) == []  # CryptoBot polling does not take Payou orders


# ---- the API ----


@pytest.fixture
async def api(db, monkeypatch):
    fake = FakePayou()
    crypto = FakeCryptoPay()
    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_throttle] = lambda: Throttle(FakeCounter())
    app.dependency_overrides[get_cryptopay] = crypto.client
    app.dependency_overrides[get_cryptopay_optional] = crypto.client
    app.dependency_overrides[get_payou_optional] = fake.client
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        client.fake = fake
        yield client


def webhook_form(order: str, amount: str, status: str = "success", intid: str = "9001", secret: str = SECRET):
    sign = md5(f"{MERCHANT}:{amount}:{secret}:{status}:{intid}:{order}")
    return {"AMOUNT": amount, "status": status, "intid": intid, "SIGN": sign, "MERCHANT_ORDER_ID": order}


async def test_plans_show_card_ways_and_checkout_makes_an_order(api, db):
    user = await make_user(db)
    await priced(db)
    await db.commit()
    plans = {p["code"]: p for p in (await api.get("/api/v1/billing/plans")).json()}
    assert plans["pro"]["card_methods"] == [
        {"code": "Insi_MoneyUAH", "currency": "UAH", "amount": 1899.0},
        {"code": "card_ru_rand_card", "currency": "RUB", "amount": 3890.0},
    ]
    assert plans["start"]["card_methods"] == []  # no card prices set
    r = await api.post(
        "/api/v1/billing/checkout", json={"plan_code": "pro", "method": "Insi_MoneyUAH"}, headers=auth(user)
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["provider"], body["method"], body["amount"], body["currency"]) == (
        "payou",
        "Insi_MoneyUAH",
        1899,
        "UAH",
    )
    assert body["pay_url"].startswith("https://payou.pro/sci/v1/?")
    r = await api.post(
        "/api/v1/billing/checkout", json={"plan_code": "pro", "method": "card_ru_rand_sbp"}, headers=auth(user)
    )
    assert r.status_code == 422 and r.json()["code"] == "PAYMENT_METHOD_NOT_AVAILABLE"
    crypto = await api.post("/api/v1/billing/checkout", json={"plan_code": "pro"}, headers=auth(user))
    assert crypto.status_code == 201 and crypto.json()["provider"] == "cryptobot"


async def test_webhook_credits_once_and_answers_payou_style(api, db):
    user = await make_user(db)
    await priced(db)
    payment = await create_payou_payment(db, user.id, "pro", "Insi_MoneyUAH", NOW)
    await db.commit()
    order = payou.order_id(payment.id)
    url = "/api/v1/billing/webhook/payou"

    bad = await api.post(url, data=webhook_form(order, "1899.00", secret="wrong"))
    assert bad.status_code == 200 and bad.text == f"{order}|error"
    wrong_amount = await api.post(url, data=webhook_form(order, "100.00"))
    assert wrong_amount.text == f"{order}|error"
    await db.refresh(payment)
    assert payment.status == PaymentStatus.PENDING

    for _ in range(2):  # a retry changes nothing
        ok = await api.post(url, data=webhook_form(order, "1899.00"))
        assert ok.status_code == 200 and ok.text == f"{order}|success"
    await db.refresh(payment)
    assert payment.status == PaymentStatus.PAID and payment.external_id == "9001"
    assert "SIGN" not in payment.raw
    status = (await api.get(f"/api/v1/billing/payments/{payment.id}", headers=auth(user))).json()
    assert status["status"] == "paid"


async def test_webhook_marks_cancelled_and_needs_keys(api, db, monkeypatch):
    user = await make_user(db)
    await priced(db)
    payment = await create_payou_payment(db, user.id, "pro", "Insi_MoneyUAH", NOW)
    await db.commit()
    order = payou.order_id(payment.id)
    r = await api.post("/api/v1/billing/webhook/payou", data=webhook_form(order, "1899.00", status="cancelled"))
    assert r.text == f"{order}|success"
    await db.refresh(payment)
    assert payment.status == PaymentStatus.EXPIRED
    monkeypatch.setattr(get_settings(), "payou_secret", None)
    r = await api.post("/api/v1/billing/webhook/payou", data=webhook_form(order, "1899.00"))
    assert r.status_code == 409


async def test_polling_a_payou_payment_activates_it(api, db):
    user = await make_user(db)
    await priced(db)
    payment = await create_payou_payment(db, user.id, "pro", "Insi_MoneyUAH", datetime.now(UTC))
    await db.commit()
    r = await api.get(f"/api/v1/billing/payments/{payment.id}", headers=auth(user))
    assert r.json()["status"] == "pending"
    api.fake.set(payment, "2")
    r = await api.get(f"/api/v1/billing/payments/{payment.id}", headers=auth(user))
    assert r.json()["status"] == "paid" and r.json()["applied_until"]


async def test_owner_sets_card_prices_and_revenue_counts_usdt(api, db):
    owner = await make_user(db, "owner@x.io")
    owner.role = UserRole.OWNER
    user = await make_user(db, "c@x.io")
    await db.commit()
    url = "/api/v1/admin/plans/pro"
    r = await api.put(url, json={"price_uah": 1899, "price_rub": 3890}, headers=auth(owner))
    assert r.status_code == 200, r.text
    pro = next(p for p in r.json() if p["code"] == "pro")
    assert (pro["price_uah"], pro["price_rub"]) == (1899.0, 3890.0)
    r = await api.put(url, json={"price_rub": None}, headers=auth(owner))  # not sold in RUB any more
    assert next(p for p in r.json() if p["code"] == "pro")["price_rub"] is None

    payment = await create_payou_payment(db, user.id, "pro", "Insi_MoneyUAH", datetime.now(UTC))
    await payou_paid(db, payou.order_id(payment.id), "1899.00", "1", {}, datetime.now(UTC))
    await db.commit()
    stats = (await api.get("/api/v1/admin/stats/finance", headers=auth(owner))).json()
    assert stats["paid_total"] == 39.0
