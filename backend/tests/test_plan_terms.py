"""Plan terms (ADR-058): 7 days / 30 days / a year, the rest of a period valued at what was paid for it."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import get_settings
from app.models import Plan, PlanTerm, Subscription
from app.models.enums import PaymentStatus, UserRole
from app.services.billing.payments import PaymentError, create_payment, create_payou_payment, mark_paid
from app.services.billing.plans import get_plan, get_term, plan_terms

from tests.test_payments import FakeCryptoPay, api, auth, make_user  # noqa: F401  # isort: skip

NOW = datetime.now(UTC)


@pytest.fixture
def provider():
    return FakeCryptoPay()


async def pay(db, provider, user, code, days, now=NOW):
    payment = await create_payment(db, provider.client(), user.id, code, now, days=days)
    invoice = provider.pay(payment.invoice_id)
    assert await mark_paid(db, invoice, now) is payment
    return payment


async def sub_of(db, user) -> Subscription:
    return await db.scalar(select(Subscription).where(Subscription.user_id == user.id))


# ---- the terms ----


async def test_plans_are_sold_for_the_owners_terms(db):
    await make_user(db)
    terms = {code: [(t.days, t.price_usdt) for t in await plan_terms(db, await get_plan(db, code))]
             for code in ("start", "pro", "business")}  # fmt: skip
    assert terms == {
        "start": [(30, Decimal("15")), (365, Decimal("120"))],  # no week: too small for a card
        "pro": [(7, Decimal("15")), (30, Decimal("39")), (365, Decimal("290"))],
        "business": [(7, Decimal("35")), (30, Decimal("99")), (365, Decimal("690"))],
    }
    plans = list(await db.scalars(select(Plan)))
    assert all(p.analytics == "full_export" and p.catalog for p in plans)  # every feature in every plan
    pro = await get_plan(db, "pro")
    assert (await get_term(db, pro, None)).days == 30 and await get_term(db, pro, 14) is None


async def test_a_year_is_invoiced_and_paid_for_a_year(db, provider):
    user = await make_user(db)
    payment = await pay(db, provider, user, "pro", 365)
    assert (payment.amount, payment.amount_usdt, payment.days) == (Decimal("290"), Decimal("290"), 365)
    assert provider.calls[0][1]["amount"] == "290.00" and "365 days" in provider.calls[0][1]["description"]
    sub = await sub_of(db, user)
    assert sub.active_until == NOW + timedelta(days=365)
    assert float(sub.day_value_usdt) == pytest.approx(290 / 365, abs=1e-4)
    with pytest.raises(PaymentError) as err:
        await create_payment(db, provider.client(), user.id, "start", NOW, days=7)
    assert err.value.code == "TERM_NOT_FOUND"


async def test_the_rest_is_worth_what_was_paid_not_the_monthly_price(db, provider):
    user = await make_user(db)
    await pay(db, provider, user, "start", 365)  # 120 for a year: 0.33 a day, not 15 / 30 = 0.5
    later = NOW + timedelta(days=65)  # 300 days left = 98.6 USD
    await pay(db, provider, user, "pro", None, later)  # Pro for 30 days: 1.3 a day -> 75.9 extra days
    sub = await sub_of(db, user)
    assert (sub.active_until - later).total_seconds() / 86400 == pytest.approx(30 + 300 * 120 / 365 / 1.3, abs=0.01)


async def test_extending_the_same_plan_averages_the_day_value(db, provider):
    user = await make_user(db)
    await pay(db, provider, user, "pro", 365)  # 290 / 365
    await pay(db, provider, user, "pro", 30)  # 365 days at 0.795 + 30 days at 1.3
    sub = await sub_of(db, user)
    assert sub.active_until == NOW + timedelta(days=395)
    assert float(sub.day_value_usdt) == pytest.approx((290 + 39) / 395, abs=1e-4)


async def test_a_card_term_has_its_own_price(db, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "payou_merchant_id", "77")
    monkeypatch.setattr(s, "payou_password", SecretStr("p"))
    monkeypatch.setattr(s, "payou_secret", SecretStr("s"))
    monkeypatch.setattr(s, "payou_methods", "Insi_MoneyUAH")
    user = await make_user(db)
    pro = await get_plan(db, "pro")
    term = await db.scalar(select(PlanTerm).where(PlanTerm.plan_id == pro.id, PlanTerm.days == 365))
    term.price_uah = Decimal("13999")
    payment = await create_payou_payment(db, user.id, "pro", "Insi_MoneyUAH", NOW, days=365)
    assert (payment.amount, payment.currency, payment.amount_usdt, payment.days) == (
        Decimal("13999"), "UAH", Decimal("290"), 365,
    )  # fmt: skip
    with pytest.raises(PaymentError) as err:  # no UAH price for the month
        await create_payou_payment(db, user.id, "pro", "Insi_MoneyUAH", NOW, days=30)
    assert err.value.code == "PAYMENT_METHOD_NOT_AVAILABLE"


# ---- the API ----


async def test_plans_api_lists_terms_and_checkout_takes_one(api, db):  # noqa: F811
    user = await make_user(db)
    await db.commit()
    plans = {p["code"]: p for p in (await api.get("/api/v1/billing/plans")).json()}
    assert [(t["days"], t["price_usdt"]) for t in plans["pro"]["terms"]] == [(7, 15.0), (30, 39.0), (365, 290.0)]
    r = await api.post("/api/v1/billing/checkout", json={"plan_code": "business", "days": 7}, headers=auth(user))
    assert r.status_code == 201, r.text
    assert (r.json()["amount"], r.json()["days"]) == (35.0, 7)
    r = await api.post("/api/v1/billing/checkout", json={"plan_code": "start", "days": 7}, headers=auth(user))
    assert r.status_code == 422 and r.json()["code"] == "TERM_NOT_FOUND"


async def test_owner_edits_the_terms(api, db):  # noqa: F811
    owner = await make_user(db, "owner@x.io")
    owner.role = UserRole.OWNER
    await db.commit()
    url = "/api/v1/admin/plans/pro"
    terms = [
        {"days": 7, "price_usdt": 19},
        {"days": 365, "price_usdt": 299, "price_uah": 13999},
        {"days": 30, "price_usdt": 1},
    ]
    r = await api.put(url, json={"terms": terms}, headers=auth(owner))
    assert r.status_code == 200, r.text
    pro = next(p for p in r.json() if p["code"] == "pro")
    assert pro["price_usdt"] == 39.0  # the base period is the plan's own price, not a term
    assert pro["terms"] == [
        {"days": 7, "price_usdt": 19.0, "price_uah": None, "price_rub": None},
        {"days": 365, "price_usdt": 299.0, "price_uah": 13999.0, "price_rub": None},
    ]
    r = await api.put(url, json={"terms": [{"days": 365, "price_usdt": 299}]}, headers=auth(owner))
    assert [t["days"] for t in next(p for p in r.json() if p["code"] == "pro")["terms"]] == [365]  # the week is gone
    r = await api.put(url, json={"name": "Pro"}, headers=auth(owner))  # terms left out: unchanged
    assert [t["days"] for t in next(p for p in r.json() if p["code"] == "pro")["terms"]] == [365]


async def test_old_payments_count_as_the_base_period(db, provider):
    user = await make_user(db)
    payment = await create_payment(db, provider.client(), user.id, "pro", NOW)
    payment.days = None  # a row from before ADR-058
    await mark_paid(db, provider.pay(payment.invoice_id), NOW)
    assert payment.status == PaymentStatus.PAID
    assert (await sub_of(db, user)).active_until == NOW + timedelta(days=30)
