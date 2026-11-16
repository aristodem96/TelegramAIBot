"""Sending letters: through the Brevo HTTPS API when `BREVO_API_KEY` is set (the server's provider blocks SMTP), else
over SMTP (Gmail). With neither, outside prod the letter goes to the log, so local registration works; in prod the
e-mail confirmation is then off (`verification_required`)."""

import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import make_msgid, parseaddr

import httpx

from app.core.config import get_settings

log = logging.getLogger("mail")


class MailError(Exception):
    pass


BREVO_URL = "https://api.brevo.com/v3/smtp/email"


def _brevo_key() -> str | None:
    key = get_settings().brevo_api_key
    return key.get_secret_value() if key and key.get_secret_value() else None


def _smtp_configured() -> bool:
    """A host, and a password whenever a user is set (a half-filled .env must not turn confirmation on)."""
    s = get_settings()
    return bool(s.smtp_host) and (not s.smtp_user or bool(s.smtp_password and s.smtp_password.get_secret_value()))


def configured() -> bool:
    return _brevo_key() is not None or _smtp_configured()


def verification_required() -> bool:
    """New registrations confirm the e-mail: `EMAIL_VERIFICATION` when set, else with SMTP or outside prod (letters go
    to the log)."""
    forced = get_settings().email_verification
    if forced is not None:
        return forced
    return configured() or get_settings().app_env != "prod"


def _send_sync(message: EmailMessage) -> None:
    s = get_settings()
    assert s.smtp_host
    context = ssl.create_default_context()
    if s.smtp_port == 465:
        server: smtplib.SMTP = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=20, context=context)
    else:
        server = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20)
    with server:
        if s.smtp_port != 465:
            server.starttls(context=context)
        if s.smtp_user and s.smtp_password:
            server.login(s.smtp_user, s.smtp_password.get_secret_value())
        server.send_message(message)


async def send_mail(to: str, subject: str, text: str, html: str | None = None) -> None:
    """Raises `MailError` when the SMTP server refused or could not be reached."""
    s = get_settings()
    message = EmailMessage()
    message["From"] = s.mail_from
    message["To"] = to
    message["Subject"] = subject
    message["Message-ID"] = make_msgid(domain="telebot.my")
    message.set_content(text)
    if html:
        message.add_alternative(html, subtype="html")
    if _brevo_key():
        await _send_brevo(to, subject, text, html)
        return
    if not configured():
        log.warning("No mail service is set, the letter is not sent. To: %s | %s\n%s", to, subject, text)
        return
    try:
        await asyncio.to_thread(_send_sync, message)
    except (smtplib.SMTPException, OSError) as exc:
        log.warning("the letter to %s was not sent: %s", to.split("@")[-1], type(exc).__name__)
        raise MailError(type(exc).__name__) from exc


async def _send_brevo(to: str, subject: str, text: str, html: str | None) -> None:
    name, address = parseaddr(get_settings().mail_from)
    payload = {
        "sender": {"name": name or "Telebot", "email": address},
        "to": [{"email": to}],
        "subject": subject,
        "textContent": text,
        **({"htmlContent": html} if html else {}),
    }
    try:
        async with httpx.AsyncClient(timeout=20) as http:
            response = await http.post(BREVO_URL, json=payload, headers={"api-key": _brevo_key() or ""})
    except httpx.HTTPError as exc:
        log.warning("the letter to %s was not sent: Brevo %s", to.split("@")[-1], type(exc).__name__)
        raise MailError(type(exc).__name__) from exc
    if response.status_code >= 300:
        log.warning("the letter to %s was not sent: Brevo HTTP %s %s", to.split("@")[-1], response.status_code,
                    response.text[:300])  # fmt: skip
        raise MailError(f"HTTP {response.status_code}")
