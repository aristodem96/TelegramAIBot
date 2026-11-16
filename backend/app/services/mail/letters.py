# ruff: noqa: E501 - letter texts and markup read better unwrapped
"""The texts of the letters in the visitor's language (uk / ru / en)."""

from html import escape

from app.core.config import get_settings

_TEXTS = {
    "verify": {
        "uk": (
            "Код підтвердження Telebot: {code}",
            "Підтвердіть email, щоб завершити реєстрацію в Telebot.",
            "Ваш код:",
            "Підтвердити email",
            "Код і кнопка діють {minutes} хв. Якщо ви не реєструвались у Telebot, просто ігноруйте цей лист.",
        ),
        "ru": (
            "Код подтверждения Telebot: {code}",
            "Подтвердите email, чтобы завершить регистрацию в Telebot.",
            "Ваш код:",
            "Подтвердить email",
            "Код и кнопка действуют {minutes} мин. Если вы не регистрировались в Telebot, просто игнорируйте это письмо.",
        ),
        "en": (
            "Telebot confirmation code: {code}",
            "Confirm your e-mail to finish signing up for Telebot.",
            "Your code:",
            "Confirm e-mail",
            "The code and the button work for {minutes} min. If you did not sign up for Telebot, just ignore this letter.",
        ),
    },
    "reset": {
        "uk": (
            "Відновлення пароля Telebot: {code}",
            "Ви попросили новий пароль для Telebot.",
            "Код для нового пароля:",
            "Задати новий пароль",
            "Код і кнопка діють {minutes} хв. Якщо ви не просили новий пароль, ігноруйте лист — пароль не зміниться.",
        ),
        "ru": (
            "Восстановление пароля Telebot: {code}",
            "Вы запросили новый пароль для Telebot.",
            "Код для нового пароля:",
            "Задать новый пароль",
            "Код и кнопка действуют {minutes} мин. Если вы не запрашивали новый пароль, игнорируйте письмо — пароль не изменится.",
        ),
        "en": (
            "Telebot password reset: {code}",
            "You asked for a new Telebot password.",
            "Your code for a new password:",
            "Set a new password",
            "The code and the button work for {minutes} min. If you did not ask for it, ignore this letter: the password stays.",
        ),
    },
}

PAGES = {"verify": "/verify-email", "reset": "/reset-password"}


def link(purpose: str, email: str, token: str) -> str:
    from urllib.parse import urlencode

    base = get_settings().public_url.rstrip("/")
    return f"{base}{PAGES[purpose]}?{urlencode({'email': email, 'token': token})}"


def letter(purpose: str, language: str, email: str, code: str, token: str) -> tuple[str, str, str]:
    """(subject, plain text, HTML)."""
    subject, intro, code_label, button, note = _TEXTS[purpose].get(language, _TEXTS[purpose]["uk"])
    minutes = get_settings().email_code_minutes
    url = link(purpose, email, token)
    subject = subject.format(code=code)
    note = note.format(minutes=minutes)
    text = f"{intro}\n\n{code_label} {code}\n\n{button}: {url}\n\n{note}\n\nTelebot — telebot.my\n"
    html = f"""<!doctype html><html><body style="margin:0;background:#f4f4f5;font-family:Arial,sans-serif;color:#18181b">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:32px 16px">
<table role="presentation" width="100%" style="max-width:480px;background:#fff;border-radius:12px;padding:32px">
<tr><td style="font-size:20px;font-weight:bold;padding-bottom:16px">Telebot</td></tr>
<tr><td style="font-size:15px;line-height:1.5;padding-bottom:16px">{escape(intro)}</td></tr>
<tr><td style="font-size:14px;color:#52525b">{escape(code_label)}</td></tr>
<tr><td style="font-size:32px;font-weight:bold;letter-spacing:6px;padding:8px 0 24px">{code}</td></tr>
<tr><td style="padding-bottom:24px"><a href="{escape(url)}" style="display:inline-block;background:#2563eb;color:#fff;
text-decoration:none;padding:12px 20px;border-radius:8px;font-weight:bold">{escape(button)}</a></td></tr>
<tr><td style="font-size:13px;color:#71717a;line-height:1.5">{escape(note)}</td></tr>
</table></td></tr></table></body></html>"""
    return subject, text, html
