"""Log in with Telegram (ADR-030): the widget's signature, login, registration, linking."""

import hashlib
import hmac
import time

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import create_access_token, hash_password
from app.models import Subscription, User
from app.models.enums import UserStatus
from app.services import telegram_login
from app.services.auth import AuthError

from tests.test_auth import PASSWORD, api, register  # isort: skip  # noqa: F401

# ruff: noqa: F811

TOKEN = "111:test-bot-token"


@pytest.fixture(autouse=True)
def bot(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "telegram_login_bot_token", SecretStr(TOKEN))
    monkeypatch.setattr(settings, "telegram_login_bot_username", "TestLoginBot")


def widget(tg_id=777, username="annie", age=0, token=TOKEN, **extra) -> dict:
    """What the Telegram Login Widget returns, signed like Telegram does."""
    data = {"id": tg_id, "first_name": "Annie", "auth_date": int(time.time()) - age, **extra}
    if username:
        data["username"] = username
    check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    data["hash"] = hmac.new(hashlib.sha256(token.encode()).digest(), check.encode(), hashlib.sha256).hexdigest()
    return data


def bearer(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


# ---- the signature ----


def test_a_right_signature_passes():
    assert telegram_login.verify(widget()) == {"id": 777, "username": "annie"}
    assert telegram_login.verify(widget(username=None))["username"] is None
    assert (
        telegram_login.verify(widget(photo_url="https://t.me/i/u.jpg", last_name="X"))["id"] == 777
    )  # every field counts


def test_a_wrong_signature_is_refused():
    forged = widget()
    forged["id"] = 1  # someone else's id with the signature of another user
    with pytest.raises(AuthError) as exc:
        telegram_login.verify(forged)
    assert exc.value.code == "TELEGRAM_LOGIN_INVALID"
    other_bot = widget(token="222:other-token")
    with pytest.raises(AuthError) as exc:
        telegram_login.verify(other_bot)
    assert exc.value.code == "TELEGRAM_LOGIN_INVALID"
    for broken in (
        {k: v for k, v in widget().items() if k != "hash"},
        {k: v for k, v in widget().items() if k != "id"},
    ):
        with pytest.raises(AuthError):
            telegram_login.verify(broken)


def test_an_added_field_breaks_the_signature():
    tampered = widget()
    tampered["username"] = "admin"
    with pytest.raises(AuthError):
        telegram_login.verify(tampered)


def test_an_old_login_is_refused():
    with pytest.raises(AuthError) as exc:
        telegram_login.verify(widget(age=get_settings().telegram_login_max_age_seconds + 60))
    assert exc.value.code == "TELEGRAM_LOGIN_EXPIRED"


def test_it_is_off_without_a_bot(monkeypatch):
    monkeypatch.setattr(get_settings(), "telegram_login_bot_token", None)
    assert not telegram_login.enabled()
    with pytest.raises(AuthError) as exc:
        telegram_login.verify(widget())
    assert exc.value.code == "TELEGRAM_LOGIN_DISABLED"


# ---- endpoints ----


async def test_config_tells_whether_the_button_is_shown(api, monkeypatch):
    config = (await api.get("/api/v1/auth/telegram/config")).json()
    assert config == {"enabled": True, "bot_username": "TestLoginBot", "bot_id": 111}
    monkeypatch.setattr(get_settings(), "telegram_login_bot_username", None)
    config = (await api.get("/api/v1/auth/telegram/config")).json()
    assert config == {"enabled": False, "bot_username": None, "bot_id": None}


async def test_a_new_person_registers_through_telegram(api, db):
    r = await api.post("/api/v1/auth/telegram", json={"auth": widget(), "accept_terms": True})
    assert r.status_code == 200, r.text
    user = r.json()["user"]
    assert user["email"] is None and user["username"] == "annie"
    assert user["telegram_linked"] is True and user["email_login"] is False and user["terms_accepted_at"]
    assert "refresh_token" in r.cookies
    row = await db.scalar(select(User).where(User.tg_user_id == 777))
    assert row.password_hash is None and row.email is None
    assert await db.scalar(select(Subscription).where(Subscription.user_id == row.id))  # the trial


async def test_without_the_terms_an_unknown_account_is_not_registered(api, db):
    r = await api.post("/api/v1/auth/telegram", json={"auth": widget()})
    assert r.status_code == 404 and r.json()["code"] == "TELEGRAM_NOT_REGISTERED"
    assert await db.scalar(select(User.id).where(User.tg_user_id == 777)) is None


async def test_a_linked_account_logs_in_again(api, db):
    first = await api.post("/api/v1/auth/telegram", json={"auth": widget(), "accept_terms": True})
    again = await api.new().post("/api/v1/auth/telegram", json={"auth": widget()})
    assert again.status_code == 200 and again.json()["user"]["id"] == first.json()["user"]["id"]
    assert len(list(await db.scalars(select(User)))) == 1


async def test_a_forged_login_is_refused_and_counted(api):
    forged = widget()
    forged["id"] = 5
    r = await api.post("/api/v1/auth/telegram", json={"auth": forged, "accept_terms": True})
    assert r.status_code == 401 and r.json()["code"] == "TELEGRAM_LOGIN_INVALID"
    assert "refresh_token" not in r.cookies
    assert any(k.startswith("throttle:login-ip") for k in api.counter.data)


async def test_a_blocked_user_cannot_log_in(api, db):
    await api.post("/api/v1/auth/telegram", json={"auth": widget(), "accept_terms": True})
    user = await db.scalar(select(User).where(User.tg_user_id == 777))
    user.status = UserStatus.BLOCKED
    await db.commit()
    r = await api.new().post("/api/v1/auth/telegram", json={"auth": widget()})
    assert r.status_code == 403 and r.json()["code"] == "USER_BLOCKED"


async def test_link_and_unlink(api, db):
    registered = await register(api, "mail@example.com")
    assert registered.status_code == 201
    user = await db.scalar(select(User).where(User.email == "mail@example.com"))
    assert user.tg_user_id is None
    r = await api.post("/api/v1/auth/telegram/link", json={"auth": widget()}, headers=bearer(user))
    assert r.status_code == 200 and r.json()["telegram_linked"] is True and r.json()["email_login"] is True
    login = await api.new().post("/api/v1/auth/telegram", json={"auth": widget()})
    assert login.json()["user"]["email"] == "mail@example.com"  # the same user, now also by Telegram

    r = await api.delete("/api/v1/auth/telegram/link", headers=bearer(user))
    assert r.status_code == 200 and r.json()["telegram_linked"] is False
    assert (await api.new().post("/api/v1/auth/telegram", json={"auth": widget()})).status_code == 404


async def test_a_telegram_account_links_to_one_user_only(api, db):
    other = User(email="other@example.com", password_hash=hash_password(PASSWORD), tg_user_id=777)
    mine = User(email="mine@example.com", password_hash=hash_password(PASSWORD))
    db.add_all([other, mine])
    await db.commit()
    r = await api.post("/api/v1/auth/telegram/link", json={"auth": widget()}, headers=bearer(mine))
    assert r.status_code == 409 and r.json()["code"] == "TELEGRAM_ALREADY_LINKED"
    mine.tg_user_id = 888
    await db.commit()
    r = await api.post("/api/v1/auth/telegram/link", json={"auth": widget(tg_id=999)}, headers=bearer(mine))
    assert r.status_code == 409  # unlink the first one before linking another


async def test_the_last_way_to_log_in_cannot_be_unlinked(api, db):
    await api.post("/api/v1/auth/telegram", json={"auth": widget(), "accept_terms": True})
    user = await db.scalar(select(User).where(User.tg_user_id == 777))
    r = await api.delete("/api/v1/auth/telegram/link", headers=bearer(user))
    assert r.status_code == 409 and r.json()["code"] == "TELEGRAM_ONLY_LOGIN"
    assert (await api.get("/api/v1/auth/telegram/link")).status_code in (404, 405)


async def test_linking_needs_a_login(api):
    assert (await api.post("/api/v1/auth/telegram/link", json={"auth": widget()})).status_code == 401
