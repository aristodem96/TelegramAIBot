"""Sending letters over SMTP (Gmail by default). Without SMTP_HOST outside prod the letter goes to the log, so local
registration works; in prod without SMTP the e-mail confirmation is off (`verification_required`)."""

import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import make_msgid

from app.core.config import get_settings

log = logging.getLogger("mail")


class MailError(Exception):
    pass


def configured() -> bool:
    """A host, and a password whenever a user is set (a half-filled .env must not turn confirmation on)."""
    s = get_settings()
    return bool(s.smtp_host) and (not s.smtp_user or bool(s.smtp_password and s.smtp_password.get_secret_value()))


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
    if not configured():
        log.warning("SMTP is not set, the letter is not sent. To: %s | %s\n%s", to, subject, text)
        return
    try:
        await asyncio.to_thread(_send_sync, message)
    except (smtplib.SMTPException, OSError) as exc:
        log.warning("the letter to %s was not sent: %s", to.split("@")[-1], type(exc).__name__)
        raise MailError(type(exc).__name__) from exc
