"""Log in with Google (ADR-059): the ID token check, login, registration, linking to the same e-mail, linking."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import hash_password
from app.models import Subscription, User
from app.models.enums import UserStatus
from app.services import google_login
from app.services.auth import AuthError

from tests.test_auth import PASSWORD, api, register  # isort: skip  # noqa: F401
from tests.test_telegram_login import bearer, bot, widget  # isort: skip  # noqa: F401

# ruff: noqa: F811

CLIENT_ID = "123-test.apps.googleusercontent.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def google(monkeypatch):
    monkeypatch.setattr(get_settings(), "google_client_id", CLIENT_ID)
    monkeypatch.setattr(google_login, "_signing_key", lambda token: KEY.public_key())


def token(sub="g-1", email="annie@gmail.com", verified=True, age=0, key=KEY, **over) -> str:
    """An ID token as Google signs it."""
    now = int(time.time()) - age
    claims = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": sub,
        "email": email,
        "email_verified": verified,
        "name": "Annie",
        "iat": now,
        "exp": now + 3600,
        **over,
    }
    return jwt.encode(claims, key, algorithm="RS256")


# ---- the token ----


async def test_a_valid_token_passes():
    who = await google_login.verify(token(email="Annie@Gmail.com"))
    assert (who.sub, who.email, who.name) == ("g-1", "annie@gmail.com", "Annie")
    assert (await google_login.verify(token(verified=False))).email is None


@pytest.mark.parametrize(
    "bad",
    [
        token(key=OTHER_KEY),  # not signed by Google
        token(aud="someone-else.apps.googleusercontent.com"),  # issued to another site
        token(iss="https://evil.example.com"),
        token(sub=""),
    ],
)
async def test_a_wrong_token_is_refused(bad):
    with pytest.raises(AuthError) as exc:
        await google_login.verify(bad)
    assert exc.value.code == "GOOGLE_LOGIN_INVALID"


async def test_an_expired_token_is_refused():
    with pytest.raises(AuthError) as exc:
        await google_login.verify(token(age=3600 + 120))
    assert exc.value.code == "GOOGLE_LOGIN_EXPIRED"


async def test_it_is_off_without_a_client_id(api, monkeypatch):
    monkeypatch.setattr(get_settings(), "google_client_id", None)
    assert (await api.get("/api/v1/auth/google/config")).json() == {"enabled": False, "client_id": None}
    with pytest.raises(AuthError) as exc:
        await google_login.verify(token())
    assert exc.value.code == "GOOGLE_LOGIN_DISABLED"


# ---- endpoints ----


async def test_config(api):
    assert (await api.get("/api/v1/auth/google/config")).json() == {"enabled": True, "client_id": CLIENT_ID}


async def test_a_new_person_registers_through_google(api, db):
    r = await api.post("/api/v1/auth/google", json={"credential": token(), "accept_terms": True})
    assert r.status_code == 200, r.text
    user = r.json()["user"]
    assert user["email"] == "annie@gmail.com" and user["google_linked"] is True and user["email_login"] is False
    assert "refresh_token" in r.cookies
    row = await db.scalar(select(User).where(User.google_sub == "g-1"))
    assert row.email_verified_at is not None and row.password_hash is None
    assert await db.scalar(select(Subscription).where(Subscription.user_id == row.id))  # the trial
    again = await api.new().post("/api/v1/auth/google", json={"credential": token()})
    assert again.status_code == 200 and again.json()["user"]["id"] == row.id


async def test_without_the_terms_an_unknown_account_is_not_registered(api, db):
    r = await api.post("/api/v1/auth/google", json={"credential": token()})
    assert r.status_code == 404 and r.json()["code"] == "GOOGLE_NOT_REGISTERED"
    assert await db.scalar(select(User.id)) is None


async def test_an_unconfirmed_google_email_does_not_register(api):
    r = await api.post("/api/v1/auth/google", json={"credential": token(verified=False), "accept_terms": True})
    assert r.status_code == 422 and r.json()["code"] == "GOOGLE_EMAIL_NOT_VERIFIED"


async def test_a_forged_token_is_refused_and_counted(api):
    r = await api.post("/api/v1/auth/google", json={"credential": token(key=OTHER_KEY), "accept_terms": True})
    assert r.status_code == 401 and r.json()["code"] == "GOOGLE_LOGIN_INVALID"
    assert any(k.startswith("throttle:login-ip") for k in api.counter.data)


async def test_the_same_email_logs_into_the_existing_user(api, db):
    """The owner's decision: a Google account with the e-mail of a user is linked to that user automatically."""
    mine = User(email="annie@gmail.com", password_hash=hash_password(PASSWORD), email_verified_at=None)
    db.add(mine)
    await db.commit()
    mine_id = mine.id
    r = await api.post("/api/v1/auth/google", json={"credential": token(email="ANNIE@gmail.com")})
    assert r.status_code == 200, r.text
    assert r.json()["user"]["id"] == mine_id and r.json()["user"]["google_linked"] is True
    await db.refresh(mine)
    # Nobody had confirmed the address: the password typed at registration is dropped, the address is now confirmed.
    assert mine.password_hash is None and mine.email_verified_at is not None
    assert await db.scalar(select(Subscription).where(Subscription.user_id == mine_id))


async def test_a_confirmed_user_keeps_the_password(api, db):
    r = await register(api, "annie@gmail.com")
    assert r.status_code == 201
    user = await db.scalar(select(User).where(User.email == "annie@gmail.com"))
    assert user.email_verified_at is not None  # confirmation is off in tests
    r = await api.new().post("/api/v1/auth/google", json={"credential": token()})
    assert r.status_code == 200 and r.json()["user"]["email_login"] is True


async def test_an_email_linked_to_another_google_account_is_refused(api, db):
    db.add(User(email="annie@gmail.com", google_sub="g-old"))
    await db.commit()
    r = await api.post("/api/v1/auth/google", json={"credential": token(sub="g-new"), "accept_terms": True})
    assert r.status_code == 409 and r.json()["code"] == "GOOGLE_ALREADY_LINKED"


async def test_a_blocked_user_cannot_log_in(api, db):
    db.add(User(email="annie@gmail.com", password_hash=hash_password(PASSWORD), status=UserStatus.BLOCKED))
    await db.commit()
    r = await api.post("/api/v1/auth/google", json={"credential": token()})
    assert r.status_code == 403 and r.json()["code"] == "USER_BLOCKED"
    assert await db.scalar(select(User.google_sub)) is None


async def test_link_and_unlink(api, db):
    await register(api, "mail@example.com")
    user = await db.scalar(select(User).where(User.email == "mail@example.com"))
    r = await api.post("/api/v1/auth/google/link", json={"credential": token()}, headers=bearer(user))
    assert r.status_code == 200 and r.json()["google_linked"] is True
    assert r.json()["email"] == "mail@example.com"  # our e-mail stays, Google's is only another way in
    login = await api.new().post("/api/v1/auth/google", json={"credential": token()})
    assert login.json()["user"]["id"] == user.id
    r = await api.delete("/api/v1/auth/google/link", headers=bearer(user))
    assert r.status_code == 200 and r.json()["google_linked"] is False


async def test_a_telegram_user_gets_the_google_email(api, db):
    await api.post("/api/v1/auth/telegram", json={"auth": widget(), "accept_terms": True})
    user = await db.scalar(select(User).where(User.tg_user_id == 777))
    r = await api.post("/api/v1/auth/google/link", json={"credential": token()}, headers=bearer(user))
    assert r.json()["email"] == "annie@gmail.com"
    # With Google linked, Telegram is no longer the only way in, and the other way round.
    assert (await api.delete("/api/v1/auth/telegram/link", headers=bearer(user))).status_code == 200
    r = await api.delete("/api/v1/auth/google/link", headers=bearer(user))
    assert r.status_code == 409 and r.json()["code"] == "GOOGLE_ONLY_LOGIN"


async def test_a_google_account_links_to_one_user_only(api, db):
    other = User(email="other@example.com", google_sub="g-1")
    mine = User(email="mine@example.com", password_hash=hash_password(PASSWORD))
    db.add_all([other, mine])
    await db.commit()
    r = await api.post("/api/v1/auth/google/link", json={"credential": token()}, headers=bearer(mine))
    assert r.status_code == 409 and r.json()["code"] == "GOOGLE_ALREADY_LINKED"


async def test_a_google_user_sets_a_password_through_forgot(api, db, monkeypatch):
    await api.post("/api/v1/auth/google", json={"credential": token(), "accept_terms": True})
    sent = []

    async def fake_send(codes, purpose, email, language, *, quiet=False):
        sent.append((purpose, email))

    from app.api.v1 import auth as auth_api

    monkeypatch.setattr(auth_api, "_send_code", fake_send)
    assert (await api.post("/api/v1/auth/password/forgot", json={"email": "annie@gmail.com"})).status_code == 204
    assert sent == [("reset", "annie@gmail.com")]
