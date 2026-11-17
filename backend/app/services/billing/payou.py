"""Payou (ADR-057): card payments in UAH / RUB on Payou's own page (SCI), its webhook and the order status.

Signatures are md5, as Payou documents them:
- payment link: md5(id:summ:password:sistems:order_id)
- status:       md5(id:password:order_id)
- webhook:      md5(merchant_id:AMOUNT:secret:status:intid:MERCHANT_ORDER_ID)
"""

import hashlib
import hmac
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode

import httpx

from app.core.config import get_settings
from app.services.billing.cryptobot import CryptoPayError, PaymentsUnavailable

ORDER_PREFIX = "TB"
PROVIDER = "payou"


@dataclass(frozen=True)
class Method:
    """One Payou payment system: its currency and the amounts Payou accepts (from Payou's conditions, 2026-11-17)."""

    code: str
    currency: str  # UAH / RUB
    min_amount: Decimal
    max_amount: Decimal | None


METHODS: dict[str, Method] = {
    m.code: m
    for m in (
        Method("Insi_MoneyUAH", "UAH", Decimal(500), Decimal(29_999)),  # Ukraine, Quasi
        Method("MoneyUAH_PAd", "UAH", Decimal(500), Decimal(24_999)),  # Ukraine, P2P
        Method("card_ru_rand_card", "RUB", Decimal(1_000), Decimal(150_000)),  # Russian card
        Method("card_ru_rand_tg", "RUB", Decimal(1_000), Decimal(150_000)),  # cross-border (Abkhazia, Uzbekistan...)
        Method("card_ru_rand_sbp", "RUB", Decimal(5_000), None),  # SBP, local P2P
        Method("MoneyRUB_prm_qr", "RUB", Decimal(4_000), Decimal(100_000)),  # NSPK QR
    )
}


class PayouError(CryptoPayError):
    """Payou is unreachable or answered with an error (same API error code as CryptoBot: PAYMENT_PROVIDER_ERROR)."""


@dataclass(frozen=True)
class PayouConfig:
    merchant_id: str
    password: str
    secret: str
    base_url: str


def config() -> PayouConfig:
    """The keys; `PaymentsUnavailable` (409 PAYMENTS_UNAVAILABLE) when any is missing."""
    s = get_settings()
    password = s.payou_password.get_secret_value() if s.payou_password else ""
    secret = s.payou_secret.get_secret_value() if s.payou_secret else ""
    if not (s.payou_merchant_id and password and secret):
        raise PaymentsUnavailable("Card payments are not configured")
    return PayouConfig(s.payou_merchant_id, password, secret, s.payou_base_url.rstrip("/"))


def configured() -> bool:
    try:
        config()
    except PaymentsUnavailable:
        return False
    return True


def enabled_methods() -> list[Method]:
    """The systems switched on in PAYOU_METHODS, in that order; unknown codes are skipped."""
    codes = [c.strip() for c in get_settings().payou_methods.split(",") if c.strip()]
    return [METHODS[c] for c in codes if c in METHODS]


def fits(method: Method, amount: Decimal | None) -> bool:
    if amount is None or amount < method.min_amount:
        return False
    return method.max_amount is None or amount <= method.max_amount


def _md5(value: str) -> str:
    return hashlib.md5(value.encode()).hexdigest()  # noqa: S324 - the signature scheme is Payou's


def money(amount: Decimal) -> str:
    """Payou's amount format: a dot and two decimals (`100.00`)."""
    return f"{amount.quantize(Decimal('0.01')):.2f}"


def order_id(payment_id: int) -> str:
    return f"{ORDER_PREFIX}{payment_id}"


def payment_id_of(order: str) -> int | None:
    if not order.startswith(ORDER_PREFIX) or not order[len(ORDER_PREFIX) :].isdigit():
        return None
    return int(order[len(ORDER_PREFIX) :])


def payment_hash(cfg: PayouConfig, summ: str, system: str, order: str) -> str:
    return _md5(f"{cfg.merchant_id}:{summ}:{cfg.password}:{system}:{order}")


def status_hash(cfg: PayouConfig, order: str) -> str:
    return _md5(f"{cfg.merchant_id}:{cfg.password}:{order}")


def webhook_sign(cfg: PayouConfig, amount: str, status: str, intid: str, order: str) -> str:
    return _md5(f"{cfg.merchant_id}:{amount}:{cfg.secret}:{status}:{intid}:{order}")


def verify_webhook(cfg: PayouConfig, form: dict[str, str]) -> bool:
    expected = webhook_sign(
        cfg, form.get("AMOUNT", ""), form.get("status", ""), form.get("intid", ""), form.get("MERCHANT_ORDER_ID", "")
    )
    return hmac.compare_digest(expected, form.get("SIGN", "").strip().lower())


def pay_url(cfg: PayouConfig, *, system: str, amount: Decimal, order: str, user_id: int, comment: str) -> str:
    """The Payou page link. Payou asks for a user code and an e-mail for its anti-fraud; we send our user id and an
    impersonal address, not the user's e-mail."""
    summ = money(amount)
    domain = (get_settings().public_url.split("://", 1)[-1].split("/", 1)[0] or "telebot.my").split(":", 1)[0]
    params = {
        "id": cfg.merchant_id,
        "sistems": system,
        "summ": summ,
        "order_id": order,
        "hash": payment_hash(cfg, summ, system, order),
        "user_code": str(user_id),
        "user_email": f"u{user_id}@{domain}",
        "Coment": comment[:200],
    }
    return f"{cfg.base_url}/sci/v1/?{urlencode(params)}"


def parse_amount(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return None


class PayouClient:
    """The status request (`api/status2`, by our order id)."""

    def __init__(self, cfg: PayouConfig, http: httpx.AsyncClient | None = None) -> None:
        self._cfg = cfg
        self._http = http

    @classmethod
    def from_settings(cls, http: httpx.AsyncClient | None = None) -> "PayouClient":
        return cls(config(), http)

    @property
    def cfg(self) -> PayouConfig:
        return self._cfg

    async def status(self, order: str) -> dict[str, Any]:
        """Payou's answer, e.g. {"status": "success" | "processing" | "cancelled" | ..., "summ": "749.00", ...}."""
        params = {"id": self._cfg.merchant_id, "order_id": order, "hash": status_hash(self._cfg, order)}
        client = self._http or httpx.AsyncClient(timeout=20)
        try:
            response = await client.get(f"{self._cfg.base_url}/api/status2/", params=params)
        except httpx.HTTPError as exc:
            raise PayouError(f"Payou is unreachable: {type(exc).__name__}") from exc
        finally:
            if self._http is None:
                await client.aclose()
        try:
            data = response.json()
        except ValueError as exc:
            raise PayouError(f"Payou answered with HTTP {response.status_code}") from exc
        if not isinstance(data, dict):
            raise PayouError("Payou answered with an unexpected body")
        if response.status_code >= 400 or (data.get("status") == "error" and "order_id" not in data):
            raise PayouError(f"Payou error: {data.get('message') or data.get('error') or response.status_code}")
        return data
