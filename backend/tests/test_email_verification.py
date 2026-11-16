"""ADR-053: confirmation of new registrations by e-mail, password reset, throwaway mailboxes."""

import re
import time
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.api.deps import get_email_codes, get_throttle
from app.core.config import get_settings
from app.db.session import get_db
from app.main import create_app
from app.models import Subscription, User
from app.services.auth import Throttle
from app.services.mail import letters, mailer
from app.services.mail.codes import EmailCodes

from tests.test_auth import PASSWORD, FakeCounter  # isort: skip

NEW_PASSWORD = "another-strong-pass-42"


class FakeRedis:
    """The Redis commands the code store uses, with lifetimes on a fake clock."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.until: dict[str, float] = {}
        self.now = time.time()

    def _alive(self, key: str) -> bool:
        if key in self.until and self.until[key] <= self.now:
            self.data.pop(key, None)
            self.until.pop(key, None)
        return key in self.data

    async def set(self, key, value, ex=None, nx=False):
        if nx and self._alive(key):
            return None
        self.data[key] = value
        if ex:
            self.until[key] = self.now + ex
        return True

    async def get(self, key):
        return self.data.get(key) if self._alive(key) else None

    async def delete(self, *keys):
        return sum(self.data.pop(k, None) is not None for k in keys)

    async def incr(self, key):
        value = int(self.data[key]) + 1 if self._alive(key) else 1
        self.data[key] = str(value)
        return value

    async def expire(self, key, seconds):
        self.until[key] = self.now + seconds
        return 1

    async def ttl(self, key):
        return int(self.until[key] - self.now) if self._alive(key) and key in self.until else -1


@pytest.fixture
async def api(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "email_verification", True)
    letters_sent: list[SimpleNamespace] = []

    async def fake_send(to, subject, text, html=None):
        code = re.search(r"\b(\d{6})\b", text).group(1)
        token = re.search(r"token=([\w-]+)", text).group(1)
        letters_sent.append(SimpleNamespace(to=to, subject=subject, text=text, code=code, token=token))

    monkeypatch.setattr(mailer, "send_mail", fake_send)
    app = create_app()
    redis = FakeRedis()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_throttle] = lambda: Throttle(FakeCounter())
    app.dependency_overrides[get_email_codes] = lambda: EmailCodes(redis)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        client.letters, client.redis, client.db = letters_sent, redis, db
        yield client


async def register(c, email="new@example.com", password=PASSWORD, language="uk"):
    body = {"email": email, "password": password, "accept_terms": True, "language": language}
    return await c.post("/api/v1/auth/register", json=body)


async def test_registration_waits_for_the_code(api):
    r = await register(api, "New@Example.com", language="ru")
    assert r.status_code == 201, r.text
    assert r.json() == {"verification_required": True, "email": "new@example.com"}
    assert "refresh_token" not in r.cookies
    user = await api.db.scalar(select(User).where(User.email == "new@example.com"))
    assert user.email_verified_at is None
    assert await api.db.scalar(select(Subscription).where(Subscription.user_id == user.id)) is None  # no trial yet
    (sent,) = api.letters
    assert sent.to == "new@example.com" and "Код подтверждения" in sent.subject
    assert "/verify-email?email=new%40example.com&token=" in sent.text

    # Logging in before the confirmation is refused (the password was right).
    r = await api.post("/api/v1/auth/login", json={"email": "new@example.com", "password": PASSWORD})
    assert r.status_code == 403 and r.json()["code"] == "EMAIL_NOT_VERIFIED"
    assert r.json()["params"] == {"email": "new@example.com"}

    wrong = "000000" if sent.code != "000000" else "111111"
    r = await api.post("/api/v1/auth/email/verify", json={"email": "new@example.com", "code": wrong})
    assert r.status_code == 422 and r.json()["code"] == "CODE_INVALID"
    r = await api.post("/api/v1/auth/email/verify", json={"email": "new@example.com", "code": sent.code})
    assert r.status_code == 200, r.text
    assert r.json()["access_token"] and "refresh_token" in r.cookies
    await api.db.refresh(user)
    assert user.email_verified_at is not None
    assert await api.db.scalar(select(Subscription).where(Subscription.user_id == user.id)) is not None

    r = await api.post("/api/v1/auth/email/verify", json={"email": "new@example.com", "code": sent.code})
    assert r.status_code == 409 and r.json()["code"] == "EMAIL_ALREADY_VERIFIED"
    r = await api.post("/api/v1/auth/login", json={"email": "new@example.com", "password": PASSWORD})
    assert r.status_code == 200


async def test_the_link_in_the_letter_confirms_too(api):
    await register(api)
    token = api.letters[0].token
    r = await api.post("/api/v1/auth/email/verify", json={"email": "new@example.com", "token": token + "x"})
    assert r.json()["code"] == "CODE_INVALID"
    r = await api.post("/api/v1/auth/email/verify", json={"email": "new@example.com", "token": token})
    assert r.status_code == 200, r.text


async def test_five_wrong_codes_end_the_code_and_resend_waits_a_minute(api):
    await register(api)
    code = api.letters[0].code
    wrong = "000000" if code != "000000" else "111111"
    body = {"email": "new@example.com", "code": wrong}
    codes = [(await api.post("/api/v1/auth/email/verify", json=body)).json()["code"] for _ in range(5)]
    assert codes == ["CODE_INVALID"] * 4 + ["CODE_EXPIRED"]
    r = await api.post("/api/v1/auth/email/verify", json={"email": "new@example.com", "code": code})
    assert r.json()["code"] == "CODE_EXPIRED"

    r = await api.post("/api/v1/auth/email/resend", json={"email": "new@example.com"})
    assert r.status_code == 429 and r.json()["code"] == "EMAIL_TOO_SOON" and r.json()["params"]["seconds"] > 0
    api.redis.now += 61
    r = await api.post("/api/v1/auth/email/resend", json={"email": "new@example.com", "language": "en"})
    assert r.status_code == 204 and len(api.letters) == 2 and "confirmation code" in api.letters[1].subject
    r = await api.post("/api/v1/auth/email/verify", json={"email": "new@example.com", "code": api.letters[1].code})
    assert r.status_code == 200
    # Unknown or confirmed addresses get the same answer and no letter.
    assert (await api.post("/api/v1/auth/email/resend", json={"email": "nobody@example.com"})).status_code == 204
    assert (await api.post("/api/v1/auth/email/resend", json={"email": "new@example.com"})).status_code == 204
    assert len(api.letters) == 2


async def test_an_unconfirmed_address_can_be_registered_again(api):
    await register(api)
    api.redis.now += 61
    r = await register(api, password=NEW_PASSWORD)
    assert r.status_code == 201 and len(api.letters) == 2
    assert len(list(await api.db.scalars(select(User).where(User.email == "new@example.com")))) == 1
    await api.post("/api/v1/auth/email/verify", json={"email": "new@example.com", "code": api.letters[1].code})
    r = await api.post("/api/v1/auth/login", json={"email": "new@example.com", "password": NEW_PASSWORD})
    assert r.status_code == 200
    r = await register(api)
    assert r.status_code == 409 and r.json()["code"] == "EMAIL_TAKEN"


async def test_throwaway_mailboxes_are_refused(api):
    r = await register(api, "bot@yopmail.com")
    assert r.status_code == 422 and r.json()["code"] == "EMAIL_DISPOSABLE"
    r = await register(api, "bot@inbox.mailinator.com")
    assert r.json()["code"] == "EMAIL_DISPOSABLE"
    assert api.letters == []


async def test_password_reset(api):
    await register(api)
    await api.post("/api/v1/auth/email/verify", json={"email": "new@example.com", "code": api.letters[0].code})
    old = await api.post("/api/v1/auth/login", json={"email": "new@example.com", "password": PASSWORD})
    old_cookie = old.cookies["refresh_token"]

    assert (await api.post("/api/v1/auth/password/forgot", json={"email": "nobody@example.com"})).status_code == 204
    assert (await api.post("/api/v1/auth/password/forgot", json={"email": "not an email"})).status_code == 204
    assert len(api.letters) == 1
    r = await api.post("/api/v1/auth/password/forgot", json={"email": "New@example.com"})
    assert r.status_code == 204 and len(api.letters) == 2
    reset = api.letters[1]
    assert "Відновлення пароля" in reset.subject and "/reset-password?email=" in reset.text

    r = await api.post(
        "/api/v1/auth/password/reset", json={"email": "new@example.com", "code": reset.code, "password": "short"}
    )
    assert r.json()["code"] == "PASSWORD_LENGTH"
    r = await api.post(
        "/api/v1/auth/password/reset",
        json={"email": "new@example.com", "token": reset.token, "password": NEW_PASSWORD},
    )
    assert r.status_code == 200, r.text and r.json()["access_token"]
    r = await api.post("/api/v1/auth/login", json={"email": "new@example.com", "password": PASSWORD})
    assert r.json()["code"] == "INVALID_CREDENTIALS"
    r = await api.post("/api/v1/auth/login", json={"email": "new@example.com", "password": NEW_PASSWORD})
    assert r.status_code == 200
    r = await api.post("/api/v1/auth/refresh", cookies={"refresh_token": old_cookie})
    assert r.status_code == 401  # the other sessions ended


async def test_without_confirmation_registration_logs_in_at_once(api, monkeypatch):
    monkeypatch.setattr(get_settings(), "email_verification", False)
    r = await register(api)
    assert r.status_code == 201 and r.json()["access_token"] and api.letters == []
    user = await api.db.scalar(select(User).where(User.email == "new@example.com"))
    assert user.email_verified_at is not None


def test_letter_link_uses_the_public_address(monkeypatch):
    monkeypatch.setattr(get_settings(), "public_url", "https://telebot.my/")
    assert letters.link("reset", "a+b@x.io", "tok") == "https://telebot.my/reset-password?email=a%2Bb%40x.io&token=tok"


async def test_brevo_is_used_when_its_key_is_set(monkeypatch):
    from pydantic import SecretStr

    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(201 if len(sent) == 1 else 401, json={})

    real = httpx.AsyncClient
    monkeypatch.setattr(mailer.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(get_settings(), "brevo_api_key", SecretStr("xkeysib-test"))
    monkeypatch.setattr(get_settings(), "mail_from", "Telebot <noreply@telebot.my>")
    assert mailer.configured()
    await mailer.send_mail("a@x.io", "Subject", "text", "<b>html</b>")
    body = sent[0].read().decode()
    assert sent[0].url == mailer.BREVO_URL and sent[0].headers["api-key"] == "xkeysib-test"
    assert '"sender":{"name":"Telebot","email":"noreply@telebot.my"}' in body.replace(" ", "")
    with pytest.raises(mailer.MailError):
        await mailer.send_mail("a@x.io", "Subject", "text")
