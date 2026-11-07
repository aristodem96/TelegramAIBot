"""Crypto Pay API (@CryptoBot): invoices and webhook signature (docs/modules/billing.md)."""

import hashlib
import hmac
from decimal import Decimal
from typing import Any

import httpx

from app.core.config import get_settings
from app.services.errors import ServiceError

MAINNET = "https://pay.crypt.bot/api"
TESTNET = "https://testnet-pay.crypt.bot/api"
ASSET = "USDT"
SIGNATURE_HEADER = "crypto-pay-api-signature"


class CryptoPayError(ServiceError):
    code = "PAYMENT_PROVIDER_ERROR"
    kind = "conflict"


class PaymentsUnavailable(ServiceError):
    """No Crypto Pay token is configured."""

    code = "PAYMENTS_UNAVAILABLE"
    kind = "conflict"


def verify_signature(token: str, body: bytes, signature: str | None) -> bool:
    """HMAC-SHA256 of the raw body with the key SHA256(api token), compared in constant time."""
    if not signature:
        return False
    key = hashlib.sha256(token.encode()).digest()
    expected = hmac.new(key, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


def invoice_url(invoice: dict[str, Any]) -> str | None:
    """The link the user pays at (the field name changed between API versions)."""
    return invoice.get("bot_invoice_url") or invoice.get("pay_url") or invoice.get("web_app_invoice_url")


class CryptoPayClient:
    def __init__(self, token: str, *, testnet: bool, http: httpx.AsyncClient | None = None) -> None:
        self._token = token
        self._base = TESTNET if testnet else MAINNET
        self._http = http

    @classmethod
    def from_settings(cls, http: httpx.AsyncClient | None = None) -> "CryptoPayClient":
        settings = get_settings()
        if settings.cryptobot_token is None or not settings.cryptobot_token.get_secret_value():
            raise PaymentsUnavailable("Payments are not configured")
        return cls(settings.cryptobot_token.get_secret_value(), testnet=settings.cryptobot_testnet, http=http)

    async def _call(self, method: str, params: dict[str, Any]) -> Any:
        client = self._http or httpx.AsyncClient(timeout=20)
        try:
            response = await client.post(
                f"{self._base}/{method}", json=params, headers={"Crypto-Pay-API-Token": self._token}
            )
        except httpx.HTTPError as exc:
            raise CryptoPayError(f"Crypto Pay is unreachable: {type(exc).__name__}") from exc
        finally:
            if self._http is None:
                await client.aclose()
        try:
            data = response.json()
        except ValueError as exc:
            raise CryptoPayError(f"Crypto Pay answered with HTTP {response.status_code}") from exc
        if not data.get("ok"):
            error = data.get("error")
            name = error.get("name") if isinstance(error, dict) else error
            raise CryptoPayError(f"Crypto Pay error: {name or response.status_code}")
        return data["result"]

    async def create_invoice(
        self, amount: Decimal, *, payload: str, description: str, expires_in: int
    ) -> dict[str, Any]:
        return await self._call(
            "createInvoice",
            {
                "currency_type": "crypto",
                "asset": ASSET,
                "amount": format(amount, "f"),
                "description": description[:1024],
                "payload": payload,
                "expires_in": expires_in,
                "allow_comments": False,
                "allow_anonymous": False,
            },
        )

    async def get_invoices(self, invoice_ids: list[int]) -> list[dict[str, Any]]:
        if not invoice_ids:
            return []
        result = await self._call(
            "getInvoices", {"invoice_ids": ",".join(map(str, invoice_ids)), "count": min(len(invoice_ids), 1000)}
        )
        return result["items"] if isinstance(result, dict) else list(result)  # older API versions return a list
