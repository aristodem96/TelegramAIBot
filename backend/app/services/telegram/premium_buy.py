"""Buying Telegram Premium for an account through @PremiumBot (ADR-045).

How it works (verified live 2026-11-14): `/start` makes the bot send an invoice message (the monthly Premium
subscription; the yearly one is a button). `payments.getPaymentForm` for that message says who takes the card (the
provider, a public key, where to send the card). The BROWSER sends the card to the provider and gets a one-time token;
the account then gives the token to `payments.sendPaymentForm`. The answer is either the payment result or a
3-D Secure page the user confirms in the bank. The card number never reaches this code.

The purchase is a monthly SUBSCRIPTION that renews by itself until it is cancelled in Telegram (`save_recurring`)."""

import asyncio
import base64
import binascii
import json
import re
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from telethon import TelegramClient, events
from telethon.errors import RPCError
from telethon.tl.functions.payments import GetPaymentFormRequest, SendPaymentFormRequest
from telethon.tl.types import (
    DataJSON,
    InputInvoiceMessage,
    InputPaymentCredentials,
    MessageMediaInvoice,
    UpdateServiceNotification,
)
from telethon.tl.types.payments import PaymentVerificationNeeded

from app.services.telegram.access import telegram_messages

PREMIUM_BOT = "PremiumBot"
SUPPORTED_PROVIDERS = {"smartglocal"}  # the card form is built for these (the token format is the provider's)
INVOICE_WAIT = 25  # seconds to wait for the bot's invoice after /start
SERVICE_PERIOD = timedelta(days=30)  # one paid month
_UNTIL = re.compile(r"until\s+(\d{1,2}\s+\w{3}\s+\d{4}\s+\d{2}:\d{2}:\d{2})", re.IGNORECASE)


class PremiumBuyError(Exception):
    def __init__(self, code: str, message: str | None = None) -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class Offer:
    msg_id: int
    amount: int  # smallest unit: 18999 = 189.99
    currency: str
    provider: str | None
    tokenize_url: str | None
    public_token: str | None
    web_url: str | None = None  # the provider's own payment page, when there is no card form of ours (ADR-055)

    @property
    def supported(self) -> bool:
        return self.provider in SUPPORTED_PROVIDERS and bool(self.tokenize_url) and bool(self.public_token)


@dataclass(frozen=True)
class PayResult:
    verification_url: str | None  # set: the bank wants 3-D Secure; None: the payment went through


EXPLANATION_WAIT = 3.0  # seconds for Telegram's explanation of a refusal to arrive
EXPLANATION_MAX = 480


async def telegram_explanation(client: TelegramClient, since: datetime, pushed: list[str]) -> str | None:
    """Why Telegram refused (a 406 error comes with an explanation sent apart): the service notification pushed while
    the call ran, else the newest message of the chat with Telegram (777000) since the call started."""
    if pushed:
        return pushed[-1][:EXPLANATION_MAX]
    await asyncio.sleep(EXPLANATION_WAIT)
    if pushed:
        return pushed[-1][:EXPLANATION_MAX]
    try:
        for message in await telegram_messages(client, limit=3):
            if message.date >= since - timedelta(seconds=5):
                return message.text[:EXPLANATION_MAX]
    except Exception:  # noqa: BLE001 - the explanation is a nicety, the refusal itself is known
        return None
    return None


@asynccontextmanager
async def _notifications(client: TelegramClient) -> Any:
    """Collects Telegram's service notifications (popups included, which never reach the chat) while a call runs."""
    pushed: list[str] = []

    async def handler(update: Any) -> None:
        if isinstance(update, UpdateServiceNotification) and (update.message or "").strip():
            pushed.append(update.message.strip())

    client.add_event_handler(handler, events.Raw(UpdateServiceNotification))
    try:
        yield pushed
    finally:
        client.remove_event_handler(handler)


async def _guarded[T](client: TelegramClient, call: Callable[[], Awaitable[T]]) -> T:
    """Runs a step of the purchase; Telegram's refusal of payments for this account (406, e.g. PAYMENT_UNSUPPORTED)
    becomes `PAYMENT_UNSUPPORTED` with Telegram's own explanation as the text."""
    since = datetime.now(UTC)
    async with _notifications(client) as pushed:
        try:
            return await call()
        except RPCError as exc:
            if exc.code != 406 and "PAYMENT" not in (exc.message or ""):
                raise
            why = await telegram_explanation(client, since, pushed)
            code = "PAYMENT_UNSUPPORTED" if "UNSUPPORTED" in (exc.message or "") else (exc.message or "PAYMENT_REFUSED")
            raise PremiumBuyError(code, why or exc.message) from exc


# Where SmartGlocal turns a card into a one-time token (the same endpoint its native form names).
SMARTGLOCAL_TOKENIZE = "https://tgpb.smart-glocal.com/cds/v1/tokenize/card"
_SMARTGLOCAL_PAGE = re.compile(r"^https://payment\.smart-glocal\.com/[a-z-]+/apm/tokenize/([A-Za-z0-9+/=_-]+)/")


def page_public_token(url: str | None) -> str | None:
    """The public key SmartGlocal puts into the address of its own payment page (base64 JSON `publicToken`). With it
    the card is tokenized by our form as with the native one: the page itself only works inside Telegram (ADR-055)."""
    found = _SMARTGLOCAL_PAGE.match(url or "")
    if not found:
        return None
    raw = found.group(1)
    try:
        data = json.loads(base64.urlsafe_b64decode(raw.replace("+", "-").replace("/", "_") + "=" * (-len(raw) % 4)))
    except (ValueError, binascii.Error):
        return None
    token = data.get("publicToken") if isinstance(data, dict) else None
    return token if isinstance(token, str) and token else None


def _offer(form, invoice_msg: int, media: MessageMediaInvoice) -> Offer:
    params: dict = {}
    raw = getattr(getattr(form, "native_params", None), "data", None)
    if raw:
        try:
            params = json.loads(raw)
        except ValueError:
            params = {}
    provider = getattr(form, "native_provider", None)
    tokenize_url, public_token = params.get("tokenize_url"), params.get("public_token")
    web_url = getattr(form, "url", None) or None
    if not public_token and (page_token := page_public_token(web_url)):
        provider, tokenize_url, public_token = "smartglocal", SMARTGLOCAL_TOKENIZE, page_token
    return Offer(
        msg_id=invoice_msg,
        amount=int(media.total_amount),
        currency=str(media.currency),
        provider=provider,
        tokenize_url=tokenize_url,
        public_token=public_token,
        web_url=web_url,
    )


async def fetch_offer(client: TelegramClient) -> Offer:
    """Ask the bot for the monthly invoice and read its payment form (nothing is paid)."""
    return await _guarded(client, lambda: _fetch_offer(client))


async def _fetch_offer(client: TelegramClient) -> Offer:
    bot = await client.get_input_entity(PREMIUM_BOT)
    before = max((m.id for m in await client.get_messages(bot, limit=5)), default=0)
    await client.send_message(bot, "/start")
    deadline = asyncio.get_running_loop().time() + INVOICE_WAIT
    while asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(2)
        fresh = [
            m
            for m in await client.get_messages(bot, limit=10)
            if m.id > before and isinstance(m.media, MessageMediaInvoice)
        ]
        if fresh:
            message = min(fresh, key=lambda m: m.media.total_amount)  # the monthly one is the cheaper
            form = await client(GetPaymentFormRequest(invoice=InputInvoiceMessage(peer=bot, msg_id=message.id)))
            return _offer(form, message.id, message.media)
    raise PremiumBuyError("NO_INVOICE", "@PremiumBot did not send an invoice")


async def pay(client: TelegramClient, invoice_msg_id: int, token: str) -> PayResult:
    """Give the card token to the payment form of the invoice. The form is read again: its id is short-lived."""
    return await _guarded(client, lambda: _pay(client, invoice_msg_id, token))


async def _pay(client: TelegramClient, invoice_msg_id: int, token: str) -> PayResult:
    bot = await client.get_input_entity(PREMIUM_BOT)
    invoice = InputInvoiceMessage(peer=bot, msg_id=invoice_msg_id)
    form = await client(GetPaymentFormRequest(invoice=invoice))
    credentials = InputPaymentCredentials(data=DataJSON(data=json.dumps({"token": token, "type": "card"})))
    result = await client(SendPaymentFormRequest(form_id=form.form_id, invoice=invoice, credentials=credentials))
    if isinstance(result, PaymentVerificationNeeded):
        return PayResult(verification_url=result.url)
    return PayResult(verification_url=None)


async def premium_until(client: TelegramClient, now: datetime | None = None) -> tuple[bool, datetime]:
    """Does the account have Premium now, and until when (the bot's thank-you message says it; a month otherwise)."""
    now = now or datetime.now(UTC)
    me = await client.get_me()
    until = now + SERVICE_PERIOD
    if getattr(me, "premium", False):
        try:
            bot = await client.get_input_entity(PREMIUM_BOT)
            for message in await client.get_messages(bot, limit=5):
                found = _UNTIL.search(message.text or "")
                if found:
                    until = datetime.strptime(found.group(1), "%d %b %Y %H:%M:%S").replace(tzinfo=UTC)
                    break
        except Exception:  # noqa: BLE001 - the date is a nicety, Premium itself is certain
            pass
    return bool(getattr(me, "premium", False)), until


# ---- switching the monthly renewal off (ADR-056) ----

STOP_STEPS = 4  # /stop, then the bot's questions (confirm, a reason)
REPLY_WAIT = 20  # seconds for each answer of the bot
# Buttons of the bot's questions, several languages: what cancels, what keeps the subscription.
_CANCEL_BUTTON = re.compile(
    r"cancel|stop|unsubscri|disable|turn off|confirm|\byes\b|"
    r"отмен|отключ|отпис|подтвер|\bда\b|скасу|відмін|вимкн|підтвер|\bтак\b",
    re.IGNORECASE,
)
_KEEP_BUTTON = re.compile(
    r"keep|stay|continue|\bback\b|\bno\b|остав|продолж|назад|\bнет\b|залиш|продовж|\bні\b|не отмен|не скасо",
    re.IGNORECASE,
)
# The bot's last word, when the renewal is off.
_STOPPED = re.compile(
    r"cancel|stopped|will not (be )?renew|won.t (be )?renew|turned off|disabled|"
    r"отмен|отключ|не будет продл|скасов|вимкн|не буде продовж",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RenewalResult:
    stopped: bool
    note: str  # what the bot said last


def _buttons(message: Any) -> list[Any]:
    rows = getattr(message, "buttons", None) or []
    return [b for row in rows for b in row if not getattr(b, "url", None)]


def _choose(message: Any, clicked: set[str], step: int) -> Any | None:
    """The button that goes on with cancelling: one that says so; after the first answer (a question about the
    reason) any button that does not keep the subscription. Never the same button twice."""
    candidates = [b for b in _buttons(message) if b.text not in clicked and not _KEEP_BUTTON.search(b.text or "")]
    for button in candidates:
        if _CANCEL_BUTTON.search(button.text or ""):
            return button
    return candidates[0] if step > 0 and candidates else None


async def _next_answer(client: TelegramClient, bot: Any, seen: dict[int, str]) -> Any | None:
    """The bot's next answer: a new message, or one it edited after a button was pressed."""
    deadline = asyncio.get_running_loop().time() + REPLY_WAIT
    while asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(2)
        fresh = [
            m
            for m in await client.get_messages(bot, limit=5)
            if not getattr(m, "out", False) and seen.get(m.id) != (m.message or "")
        ]
        if fresh:
            message = max(fresh, key=lambda m: m.id)
            seen[message.id] = message.message or ""
            return message
    return None


async def stop_renewal(client: TelegramClient) -> RenewalResult:
    """`/stop` to @PremiumBot and its questions answered: the paid month stays, the next one is not charged. The bot's
    words are kept as the note: its dialogue is not documented, so the result is read from what it said last."""

    async def run() -> RenewalResult:
        bot = await client.get_input_entity(PREMIUM_BOT)
        seen = {m.id: (m.message or "") for m in await client.get_messages(bot, limit=5)}
        await client.send_message(bot, "/stop")
        notes: list[str] = []
        clicked: set[str] = set()
        for step in range(STOP_STEPS):
            answer = await _next_answer(client, bot, seen)
            if answer is None:
                break
            notes.append((answer.message or "").strip())
            button = _choose(answer, clicked, step)
            if button is None:
                break
            clicked.add(button.text)
            await button.click()
        last = next((n for n in reversed(notes) if n), "")
        return RenewalResult(stopped=bool(last) and bool(_STOPPED.search(last)), note=last[:EXPLANATION_MAX])

    return await _guarded(client, run)
