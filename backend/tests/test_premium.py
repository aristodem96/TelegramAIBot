"""Premium for accounts bought by card through @PremiumBot (ADR-045): orders, the API, the worker steps."""

import contextlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl.functions.payments import GetPaymentFormRequest, SendPaymentFormRequest
from telethon.tl.types import MessageMediaInvoice
from telethon.tl.types.payments import PaymentVerificationNeeded

from app.api.deps import get_redis
from app.api.queue import Queue, get_queue
from app.core import crypto
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import AccountEvent, PremiumOrder, TgAccount, User
from app.models.enums import AccountEventType, AccountStatus, PremiumOrderStatus
from app.services import premium as service
from app.services.telegram import premium_buy
from app.services.telegram.premium_buy import Offer, PayResult
from app.workers import tg_worker

Status = PremiumOrderStatus
NOW = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.jobs: list[tuple] = []

    async def set(self, key, value, ex=None):
        self.data[key] = value

    async def getdel(self, key):
        return self.data.pop(key, None)

    async def enqueue_job(self, function, *args, _job_id=None, _defer_by=None):
        self.jobs.append((function, args, _job_id))


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db):
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()

    def acct(user, i, **kw) -> TgAccount:
        return TgAccount(user_id=user.id, tg_user_id=i, session_enc=crypto.encrypt("S"), first_name=f"Acc{i}", **kw)

    a1, a2 = acct(a, 1), acct(a, 2)
    prem = acct(a, 3, is_premium=True)
    dead = acct(a, 4, status=AccountStatus.DEAD)
    b1 = acct(b, 5)
    db.add_all([a1, a2, prem, dead, b1])
    await db.commit()
    redis = FakeRedis()
    queue = FakeRedis()  # records enqueue_job calls

    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_redis] = lambda: redis
    app.dependency_overrides[get_queue] = lambda: Queue(queue)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield SimpleNamespace(
            c=client, a=a, b=b, a1=a1, a2=a2, prem=prem, dead=dead, b1=b1, db=db, redis=redis, queue=queue
        )


async def order(w, account, status=Status.READY, **kw) -> PremiumOrder:
    base = dict(amount=18999, currency="TRY", provider="smartglocal", tokenize_url="https://p.example/tokenize",
                public_token="tg_pub", invoice_msg_id=506)  # fmt: skip
    base.update(kw)
    o = PremiumOrder(user_id=account.user_id, account_id=account.id, status=status, **base)
    w.db.add(o)
    await w.db.commit()
    return o


# ---- the rules of an order ----


async def test_an_order_is_made_per_account_and_the_ones_that_cannot_buy_are_skipped(world):
    w = world
    await order(w, w.a2, Status.PAYING)  # a payment of a2 is under way: a second order would charge twice
    orders, skipped = await service.create_orders(w.db, w.a.id, [w.a1, w.a2, w.prem, w.dead])
    assert [o.account_id for o in orders] == [w.a1.id] and orders[0].status == Status.QUOTING
    assert {(s.account_id, s.reason) for s in skipped} == {
        (w.a2.id, "IN_PROGRESS"), (w.prem.id, "ALREADY_PREMIUM"), (w.dead.id, "ACCOUNT_NOT_ACTIVE"),
    }  # fmt: skip


async def test_an_order_that_only_asked_for_the_price_is_replaced_and_a_stale_payment_too(world):
    w = world
    old = await order(w, w.a1, Status.READY)
    stuck = await order(w, w.a2, Status.VERIFICATION)
    stuck.updated_at = datetime.now(UTC) - timedelta(hours=3)  # nobody came back for it
    await w.db.commit()
    orders, skipped = await service.create_orders(w.db, w.a.id, [w.a1, w.a2])
    assert len(orders) == 2 and skipped == []
    await w.db.refresh(old)
    assert old.status == Status.CANCELLED and old.error_code == "REPLACED"


async def test_a_batch_is_capped_and_cannot_be_empty(world):
    w = world
    with pytest.raises(service.PremiumInputError) as empty:
        await service.create_orders(w.db, w.a.id, [])
    assert empty.value.code == "NO_ACCOUNTS"
    many = [SimpleNamespace(id=i) for i in range(service.MAX_BATCH + 1)]
    with pytest.raises(service.PremiumInputError) as big:
        await service.create_orders(w.db, w.a.id, many)  # type: ignore[arg-type]
    assert big.value.code == "TOO_MANY_ACCOUNTS"


async def test_the_state_changes_follow_the_payment(world):
    w = world
    ready = await order(w, w.a1)
    await service.start_payment(w.db, w.redis, ready, "tok_12345678")
    assert ready.status == Status.PAYING and w.redis.data[service.token_key(ready.id)] == "tok_12345678"
    with pytest.raises(service.PremiumInputError) as again:  # a second click must not pay twice
        await service.start_payment(w.db, w.redis, ready, "tok_other_1")
    assert again.value.code == "ORDER_NOT_READY"
    with pytest.raises(service.PremiumInputError):
        service.cancel(ready)  # money may have moved
    with pytest.raises(service.PremiumInputError):
        service.request_check(ready)
    ready.status = Status.VERIFICATION
    service.request_check(ready)
    assert ready.status == Status.CHECKING
    until = NOW + timedelta(days=30)
    service.complete(w.db, ready, w.a1, until, NOW)
    await w.db.commit()
    assert (ready.status, ready.paid_until, w.a1.is_premium, w.a1.premium_until) == (Status.PAID, until, True, until)
    events = list(await w.db.scalars(select(AccountEvent.type).where(AccountEvent.account_id == w.a1.id)))
    assert AccountEventType.PREMIUM_CHANGED in events


# ---- the Telegram side ----


def invoice(msg_id, amount):
    return SimpleNamespace(id=msg_id, text="", media=MessageMediaInvoice(
        shipping_address_requested=False, test=False, title="Premium", description="", currency="TRY",
        total_amount=amount, start_param="",
    ))  # fmt: skip


class BotClient:
    def __init__(self, messages, provider="smartglocal", verification=None, me_premium=True):
        self.messages, self.provider, self.verification, self.me_premium = messages, provider, verification, me_premium
        self.requests, self.sent = [], []

    async def get_input_entity(self, name):
        return "bot"

    async def get_messages(self, peer, limit=10):
        return list(self.messages)

    async def send_message(self, peer, text):
        self.sent.append(text)
        self.messages.insert(0, invoice(600, 18999))
        self.messages.insert(0, invoice(601, 189990))  # the yearly one is dearer

    async def get_me(self):
        return SimpleNamespace(premium=self.me_premium)

    def add_event_handler(self, handler, event):
        self.handler = handler

    def remove_event_handler(self, handler):
        self.handler = None

    async def __call__(self, request):
        self.requests.append(request)
        if isinstance(request, GetPaymentFormRequest):
            params = '{"public_token": "tg_pub", "tokenize_url": "https://p.example/tokenize"}'
            return SimpleNamespace(
                form_id=77, native_provider=self.provider, native_params=SimpleNamespace(data=params)
            )
        if isinstance(request, SendPaymentFormRequest):
            return PaymentVerificationNeeded(self.verification) if self.verification else SimpleNamespace()
        raise AssertionError(request)


async def test_the_bot_is_asked_for_the_monthly_invoice_and_its_form_is_read(monkeypatch):
    monkeypatch.setattr(premium_buy, "INVOICE_WAIT", 5)

    async def no_sleep(_):
        return None

    monkeypatch.setattr(premium_buy.asyncio, "sleep", no_sleep)
    client = BotClient([SimpleNamespace(id=500, text="old", media=None)])
    offer = await premium_buy.fetch_offer(client)  # type: ignore[arg-type]
    assert client.sent == ["/start"]
    assert (offer.msg_id, offer.amount, offer.currency, offer.provider) == (600, 18999, "TRY", "smartglocal")  # monthly
    assert offer.tokenize_url == "https://p.example/tokenize" and offer.public_token == "tg_pub" and offer.supported
    other = await premium_buy.fetch_offer(BotClient([], provider="stripe"))  # type: ignore[arg-type]
    assert not other.supported  # a provider the card form is not built for


async def test_paying_gives_the_token_to_the_form_and_tells_3ds_from_done():
    done = BotClient([])
    assert (await premium_buy.pay(done, 600, "tok_x")).verification_url is None  # type: ignore[arg-type]
    sent = next(r for r in done.requests if isinstance(r, SendPaymentFormRequest))
    assert sent.form_id == 77 and '"token": "tok_x"' in sent.credentials.data.data
    bank = BotClient([], verification="https://bank.example/3ds")
    assert (await premium_buy.pay(bank, 600, "tok_x")).verification_url == "https://bank.example/3ds"  # type: ignore[arg-type]


async def test_the_end_date_is_read_from_the_thank_you_message():
    thanks = SimpleNamespace(text="Your premium subscription is now active until 14 Dec 2026 11:53:09 UTC.", media=None)
    has, until = await premium_buy.premium_until(BotClient([thanks]), NOW)  # type: ignore[arg-type]
    assert has and until == datetime(2026, 12, 14, 11, 53, 9, tzinfo=UTC)
    has, until = await premium_buy.premium_until(BotClient([], me_premium=False), NOW)  # type: ignore[arg-type]
    assert not has


# ---- the API ----


async def test_orders_are_created_listed_and_the_card_fields_show_only_while_waiting_for_the_card(world):
    w = world
    r = await w.c.post("/api/v1/premium/orders", json={"account_ids": [w.a1.id, w.prem.id]}, headers=auth(w.a))
    assert r.status_code == 201, r.text
    body = r.json()
    assert [o["status"] for o in body["orders"]] == ["quoting"] and body["skipped"] == [
        {"account_id": w.prem.id, "reason": "ALREADY_PREMIUM"}
    ]
    assert [j[0] for j in w.queue.jobs] == ["premium_quote"]
    got = (await w.c.get("/api/v1/premium/orders", headers=auth(w.a))).json()
    assert got[0]["account_name"] == "Acc1" and got[0]["tokenize_url"] is None
    ready = await order(w, w.a2)
    listed = {o["id"]: o for o in (await w.c.get("/api/v1/premium/orders", headers=auth(w.a))).json()}
    assert listed[ready.id]["tokenize_url"] == "https://p.example/tokenize" and listed[ready.id]["supported"] is True
    assert listed[ready.id]["public_token"] == "tg_pub"
    assert (await w.c.get("/api/v1/premium/orders", headers=auth(w.b))).json() == []


async def test_someone_elses_account_or_order_is_not_found(world):
    w = world
    assert (
        await w.c.post("/api/v1/premium/orders", json={"account_ids": [w.b1.id]}, headers=auth(w.a))
    ).status_code == 404
    theirs = await order(w, w.b1)
    for path in ("pay", "check", "cancel"):
        r = await w.c.post(
            f"/api/v1/premium/orders/{theirs.id}/{path}", json={"token": "tok_12345678"}, headers=auth(w.a)
        )
        assert r.status_code == 404, path
    too_many = list(range(1, 12))
    assert (
        await w.c.post("/api/v1/premium/orders", json={"account_ids": too_many}, headers=auth(w.a))
    ).status_code == 422


async def test_pay_keeps_the_token_in_redis_not_in_the_database_and_queues_the_payment(world):
    w = world
    ready = await order(w, w.a1)
    r = await w.c.post(f"/api/v1/premium/orders/{ready.id}/pay", json={"token": "tok_12345678"}, headers=auth(w.a))
    assert r.status_code == 200 and r.json()["status"] == "paying"
    assert "tok_12345678" not in r.text and w.redis.data[service.token_key(ready.id)] == "tok_12345678"
    assert w.queue.jobs[-1][0] == "premium_pay"
    again = await w.c.post(f"/api/v1/premium/orders/{ready.id}/pay", json={"token": "tok_87654321"}, headers=auth(w.a))
    assert again.status_code == 409 and again.json()["code"] == "ORDER_NOT_READY"  # never charged twice
    short = await w.c.post(f"/api/v1/premium/orders/{ready.id}/pay", json={"token": "x"}, headers=auth(w.a))
    assert short.status_code == 422


async def test_check_and_cancel_follow_the_state(world):
    w = world
    waiting = await order(w, w.a1, Status.VERIFICATION, verification_url="https://bank.example/3ds")
    listed = (await w.c.get("/api/v1/premium/orders", headers=auth(w.a))).json()
    assert listed[0]["verification_url"] == "https://bank.example/3ds"
    cancel = await w.c.post(f"/api/v1/premium/orders/{waiting.id}/cancel", headers=auth(w.a))
    assert cancel.status_code == 409  # the payment started: not cancelled from here
    checked = await w.c.post(f"/api/v1/premium/orders/{waiting.id}/check", headers=auth(w.a))
    assert (
        checked.status_code == 200 and checked.json()["status"] == "checking" and w.queue.jobs[-1][0] == "premium_check"
    )
    fresh = await order(w, w.a2, Status.READY)
    done = await w.c.post(f"/api/v1/premium/orders/{fresh.id}/cancel", headers=auth(w.a))
    assert done.json()["status"] == "cancelled"


# ---- the worker steps ----


class FakePool:
    def __init__(self, error=None):
        self.error, self.forgot = error, []

    @contextlib.asynccontextmanager
    async def client(self, account, urgent=False):
        assert urgent  # the user's own purchase goes ahead of background work
        if self.error:
            raise self.error
        yield object()

    async def forget(self, account_id):
        self.forgot.append(account_id)


@pytest.fixture
def worker(world, monkeypatch):
    @contextlib.asynccontextmanager
    async def factory():
        yield world.db

    monkeypatch.setattr(tg_worker, "SessionFactory", factory)
    return world


async def test_worker_quote_makes_the_order_ready_or_says_the_provider_is_not_supported(worker, monkeypatch):
    w = worker
    asked = await order(w, w.a1, Status.QUOTING, amount=None, tokenize_url=None, public_token=None, provider=None)

    async def offer(client):
        return Offer(600, 18999, "TRY", "smartglocal", "https://p.example/t", "tg_pub")

    monkeypatch.setattr(tg_worker.premium_buy, "fetch_offer", offer)
    assert await tg_worker.premium_quote({"pool": FakePool(), "redis": w.redis}, asked.id) == "ready"
    await w.db.refresh(asked)
    assert (asked.amount, asked.currency, asked.invoice_msg_id, asked.tokenize_url) == (
        18999,
        "TRY",
        600,
        "https://p.example/t",
    )

    other = await order(w, w.a2, Status.QUOTING)

    async def stripe(client):
        return Offer(601, 500, "USD", "stripe", None, None)

    monkeypatch.setattr(tg_worker.premium_buy, "fetch_offer", stripe)
    await tg_worker.premium_quote({"pool": FakePool(), "redis": w.redis}, other.id)
    await w.db.refresh(other)
    assert (other.status, other.error_code, other.error_text) == (Status.FAILED, "UNSUPPORTED_PROVIDER", "stripe")


async def test_worker_pay_goes_to_3ds_or_to_checking_and_uses_the_token_once(worker, monkeypatch):
    w = worker
    paying = await order(w, w.a1, Status.PAYING)
    w.redis.data[service.token_key(paying.id)] = "tok_12345678"
    seen = []

    async def bank(client, msg_id, token):
        seen.append((msg_id, token))
        return PayResult("https://bank.example/3ds")

    monkeypatch.setattr(tg_worker.premium_buy, "pay", bank)
    assert await tg_worker.premium_pay({"pool": FakePool(), "redis": w.redis}, paying.id) == "verification"
    await w.db.refresh(paying)
    assert seen == [(506, "tok_12345678")] and paying.verification_url == "https://bank.example/3ds"
    assert service.token_key(paying.id) not in w.redis.data  # the token is gone once used

    quick = await order(w, w.a2, Status.PAYING)
    w.redis.data[service.token_key(quick.id)] = "tok_87654321"

    async def done(client, msg_id, token):
        return PayResult(None)

    monkeypatch.setattr(tg_worker.premium_buy, "pay", done)
    assert await tg_worker.premium_pay({"pool": FakePool(), "redis": w.redis}, quick.id) == "checking"
    assert w.redis.jobs[-1][0] == "premium_check"
    assert await tg_worker.premium_pay({"pool": FakePool(), "redis": w.redis}, quick.id) == "noop"  # not paid twice


async def test_worker_pay_fails_cleanly_without_a_token_and_on_a_refused_payment_and_never_retries(worker, monkeypatch):
    w = worker
    lost = await order(w, w.a1, Status.PAYING)  # the token expired in Redis
    assert (await tg_worker.premium_pay({"pool": FakePool(), "redis": w.redis}, lost.id)) == "failed TOKEN_EXPIRED"
    refused = await order(w, w.a2, Status.PAYING)
    w.redis.data[service.token_key(refused.id)] = "tok_12345678"

    async def declined(client, msg_id, token):
        raise tg_errors.RPCError(None, "PAYMENT_FAILED", 400)

    monkeypatch.setattr(tg_worker.premium_buy, "pay", declined)
    out = await tg_worker.premium_pay({"pool": FakePool(), "redis": w.redis}, refused.id)
    await w.db.refresh(refused)
    assert out.startswith("failed") and refused.status == Status.FAILED and refused.error_code


async def test_worker_check_marks_premium_waits_and_gives_the_user_a_way_on(worker, monkeypatch):
    w = worker
    checking = await order(w, w.a1, Status.CHECKING)
    until = NOW + timedelta(days=30)

    async def has_premium(client):
        return True, until

    monkeypatch.setattr(tg_worker.premium_buy, "premium_until", has_premium)
    assert await tg_worker.premium_check({"pool": FakePool(), "redis": w.redis}, checking.id) == "paid"
    await w.db.refresh(w.a1)
    assert w.a1.is_premium and w.a1.premium_until == until

    waiting = await order(w, w.a2, Status.CHECKING, verification_url="https://bank.example/3ds")

    async def not_yet(client):
        return False, until

    monkeypatch.setattr(tg_worker.premium_buy, "premium_until", not_yet)
    ctx = {"pool": FakePool(), "redis": w.redis}
    for _ in range(service.CHECK_ATTEMPTS - 1):
        assert await tg_worker.premium_check(ctx, waiting.id) == "waiting"
    assert w.redis.jobs[-1][0] == "premium_check"
    assert await tg_worker.premium_check(ctx, waiting.id) == "verification"  # not confirmed in the bank yet
    await w.db.refresh(waiting)
    assert waiting.error_code == "NOT_CONFIRMED_YET" and waiting.verification_url


async def test_a_dead_session_fails_the_order_and_the_pool_forgets_the_account(worker):
    w = worker
    asked = await order(w, w.a1, Status.QUOTING)
    pool = FakePool(tg_errors.AuthKeyUnregisteredError(request=None))
    assert await tg_worker.premium_quote({"pool": pool, "redis": w.redis}, asked.id) == "failed ACCOUNT_DEAD"
    assert pool.forgot == [w.a1.id]


async def test_telegram_refusing_payments_comes_with_its_own_explanation(monkeypatch):
    """`/start` to @PremiumBot answered with 406 PAYMENT_UNSUPPORTED: the order shows why, as Telegram explained it."""
    from telethon.errors import RPCError
    from telethon.tl.types import UpdateServiceNotification

    async def no_sleep(_):
        return None

    monkeypatch.setattr(premium_buy.asyncio, "sleep", no_sleep)

    class Refused(BotClient):
        async def send_message(self, peer, text):
            await self.handler(UpdateServiceNotification(
                type="PAYMENT_UNSUPPORTED", message="Premium is not available in your region.", media=None,
                entities=[], popup=True,
            ))  # fmt: skip
            raise RPCError(None, "PAYMENT_UNSUPPORTED", 406)

    with pytest.raises(premium_buy.PremiumBuyError) as error:
        await premium_buy.fetch_offer(Refused([]))  # type: ignore[arg-type]
    assert error.value.code == "PAYMENT_UNSUPPORTED" and str(error.value) == "Premium is not available in your region."

    class RefusedQuietly(BotClient):  # no notification pushed: the chat with Telegram is read
        async def send_message(self, peer, text):
            raise RPCError(None, "PAYMENT_UNSUPPORTED", 406)

    async def chat(client, limit=3):
        from app.services.telegram.access import ServiceMessage

        return [ServiceMessage(message_id=9, date=datetime.now(UTC), text="Payments are unavailable.", code=None)]

    monkeypatch.setattr(premium_buy, "telegram_messages", chat)
    with pytest.raises(premium_buy.PremiumBuyError) as error:
        await premium_buy.fetch_offer(RefusedQuietly([]))  # type: ignore[arg-type]
    assert error.value.code == "PAYMENT_UNSUPPORTED" and str(error.value) == "Payments are unavailable."


async def test_an_iphone_account_buys_through_its_backup_or_waits_for_it(worker, monkeypatch):
    """ADR-055: Telegram refuses payments to an iPhone app; the backup (our api_id) gets the invoice."""
    w = worker
    w.a1.api_id = 8  # the main session is Telegram iOS
    await w.db.commit()
    waiting = await order(w, w.a1, Status.QUOTING)
    assert await tg_worker.premium_quote({"pool": FakePool(), "redis": w.redis}, waiting.id) == "waiting for the backup"
    await w.db.refresh(waiting)
    assert waiting.error_code == "PAYMENT_SESSION_NOT_READY" and datetime.fromisoformat(waiting.error_text)

    w.a1.backup_session_enc, w.a1.backup_confirmed, w.a1.backup_api_id = crypto.encrypt("B"), True, 1
    await w.db.commit()
    used = []

    @contextlib.asynccontextmanager
    async def backup_client(account):
        used.append(account.id)
        yield object()

    async def page_only(client):  # no card form of ours: the provider's page
        return Offer(700, 2600, "CLP", None, None, None, web_url="https://payment.example/apm/tokenize/x")

    monkeypatch.setattr(tg_worker.backup, "payment_client", backup_client)
    monkeypatch.setattr(tg_worker.premium_buy, "fetch_offer", page_only)
    via = await order(w, w.a1, Status.QUOTING)
    assert await tg_worker.premium_quote({"pool": FakePool(), "redis": w.redis}, via.id) == "verification"
    await w.db.refresh(via)
    assert used == [w.a1.id] and via.via_backup and via.error_code == "PAY_ON_PAGE"
    assert via.verification_url == "https://payment.example/apm/tokenize/x"


async def test_a_refused_main_session_switches_the_account_to_its_backup(worker, monkeypatch):
    w = worker

    async def refused(client):
        raise premium_buy.PremiumBuyError("PAYMENT_UNSUPPORTED", "not in your app version")

    monkeypatch.setattr(tg_worker.premium_buy, "fetch_offer", refused)
    first = await order(w, w.a2, Status.QUOTING)
    assert await tg_worker.premium_quote({"pool": FakePool(), "redis": w.redis}, first.id) == "waiting for the backup"
    await w.db.refresh(w.a2)
    assert w.a2.pay_via_backup  # from now on it pays through the backup, which the service makes


def test_the_public_key_is_read_from_the_providers_page_address():
    """ADR-055: Telegram gave only SmartGlocal's own page (it works inside Telegram only); its address carries the
    public key, so our card form tokenizes the card as with the native form."""
    import base64
    import json

    payload = base64.b64encode(json.dumps({"botId": 1, "publicToken": "pub_123"}).encode()).decode()
    url = f"https://payment.smart-glocal.com/es/apm/tokenize/{payload}/sign123"
    assert premium_buy.page_public_token(url) == "pub_123"
    assert premium_buy.page_public_token("https://example.com/apm/tokenize/x/y") is None
    assert premium_buy.page_public_token(f"https://payment.smart-glocal.com/es/apm/tokenize/{payload[:-4]}!/s") is None
    media = MessageMediaInvoice(shipping_address_requested=False, test=False, title="P", description="", currency="CLP",
                                total_amount=2600, start_param="")  # fmt: skip
    form = SimpleNamespace(native_provider=None, native_params=None, url=url)
    offer = premium_buy._offer(form, 700, media)
    assert (
        offer.supported and offer.public_token == "pub_123" and offer.tokenize_url == premium_buy.SMARTGLOCAL_TOKENIZE
    )


def test_an_order_left_on_the_providers_page_can_be_cancelled():
    from app.models import PremiumOrder

    stuck = PremiumOrder(status=Status.VERIFICATION, error_code="PAY_ON_PAGE")
    service.cancel(stuck)
    assert stuck.status == Status.CANCELLED
    bank = PremiumOrder(status=Status.VERIFICATION, error_code=None)  # 3-D Secure: the money may be moving
    with pytest.raises(service.PremiumInputError):
        service.cancel(bank)


def test_a_check_can_be_started_again_and_a_page_order_keeps_its_mark():
    """A second "check" press must run (it once reused a finished job id and stayed "checking" for good), and an order
    of the provider's page stays cancellable through the checks."""
    from app.models import PremiumOrder

    page = PremiumOrder(
        status=Status.VERIFICATION, error_code="PAY_ON_PAGE", verification_url="https://p/apm/tokenize/x/y"
    )
    service.request_check(page)
    assert (page.status, page.error_code) == (Status.CHECKING, "PAY_ON_PAGE")
    service.request_check(page)  # stuck "checking": started again
    service.cancel(page)
    assert page.status == Status.CANCELLED
    bank = PremiumOrder(status=Status.CHECKING, error_code=None, verification_url="https://bank.example/3ds")
    service.request_check(bank)
    assert bank.error_code is None
    with pytest.raises(service.PremiumInputError):
        service.cancel(bank)


# ---- ADR-056: the monthly renewal is switched off after the payment ----


class StopBot:
    """@PremiumBot answering /stop: a confirm question, then a reason question, then the last word."""

    def __init__(self, last_word="Your subscription has been cancelled. Premium stays until 9 Dec."):
        self.messages, self.sent, self.clicks, self.last_word = [], [], [], last_word

    def _say(self, msg_id, text, buttons=()):
        message = SimpleNamespace(id=msg_id, out=False, message=text, buttons=None)
        if buttons:
            message.buttons = [[SimpleNamespace(text=b, url=None, click=self._clicker(message, b)) for b in buttons]]
        self.messages.insert(0, message)

    def _clicker(self, message, text):
        async def click():
            self.clicks.append(text)
            if text == "Cancel subscription":
                self._say(902, "Why are you leaving?", ["Too expensive", "Other"])
            else:
                message.message, message.buttons = self.last_word, None  # the bot edits the question

        return click

    async def get_input_entity(self, name):
        return "bot"

    async def get_messages(self, peer, limit=5):
        return list(self.messages)[:limit]

    async def send_message(self, peer, text):
        self.sent.append(text)
        self._say(901, "Do you want to cancel Telegram Premium?", ["Keep Premium", "Cancel subscription"])

    def add_event_handler(self, handler, event):
        pass

    def remove_event_handler(self, handler):
        pass


async def test_stop_renewal_answers_the_bot_and_reads_its_last_word(monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr(premium_buy.asyncio, "sleep", no_sleep)
    bot = StopBot()
    result = await premium_buy.stop_renewal(bot)  # type: ignore[arg-type]
    assert bot.sent == ["/stop"] and bot.clicks == ["Cancel subscription", "Too expensive"]  # never "Keep Premium"
    assert result.stopped and "cancelled" in result.note

    unclear = StopBot(last_word="Thank you!")
    result = await premium_buy.stop_renewal(unclear)  # type: ignore[arg-type]
    assert not result.stopped and result.note == "Thank you!"  # not called stopped without the bot saying so


async def test_a_paid_order_switches_its_renewal_off_and_the_user_can_ask_again(worker, monkeypatch):
    w = worker
    checking = await order(w, w.a1, Status.CHECKING)

    async def has_premium(client):
        return True, NOW + timedelta(days=30)

    monkeypatch.setattr(tg_worker.premium_buy, "premium_until", has_premium)
    await tg_worker.premium_check({"pool": FakePool(), "redis": w.redis}, checking.id)
    await w.db.refresh(checking)
    assert checking.renewal == "stopping" and w.redis.jobs[-1][0] == "premium_stop_renewal"

    async def stopped(client):
        return premium_buy.RenewalResult(True, "Subscription cancelled")

    monkeypatch.setattr(tg_worker.premium_buy, "stop_renewal", stopped)
    assert await tg_worker.premium_stop_renewal({"pool": FakePool(), "redis": w.redis}, checking.id) == "stopped"
    await w.db.refresh(checking)
    assert (checking.renewal, checking.renewal_note) == ("stopped", "Subscription cancelled")

    service.request_stop_renewal(checking)  # again, e.g. the bot asked something new
    assert checking.renewal == "stopping"
    with pytest.raises(service.PremiumInputError):
        service.request_stop_renewal(checking)  # not twice at the same time
