from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.api.deps import get_throttle
from app.core.security import hash_password
from app.db.session import get_db
from app.main import create_app
from app.models import RefreshToken, User
from app.models.enums import UserStatus
from app.services import auth
from app.services.auth import Throttle

PASSWORD = "correct horse"


class FakeCounter:
    """In-memory stand-in for the Redis commands the throttle uses (no expiry needed in tests)."""

    def __init__(self) -> None:
        self.data: dict[str, int] = {}

    async def incr(self, key: str) -> int:
        self.data[key] = self.data.get(key, 0) + 1
        return self.data[key]

    async def expire(self, key: str, seconds: int) -> int:
        return 1

    async def get(self, key: str):
        return self.data.get(key)

    async def delete(self, *keys: str) -> int:
        return sum(self.data.pop(k, None) is not None for k in keys)


@pytest.fixture
async def api(db):
    app = create_app()

    async def override_db():
        yield db

    counter = FakeCounter()
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_throttle] = lambda: Throttle(counter)

    def new_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

    async with new_client() as client:
        client.new = new_client  # a second browser: its own cookies
        client.counter = counter
        yield client


async def register(client, email="User@Example.com", password=PASSWORD, terms=True):
    return await client.post(
        "/api/v1/auth/register", json={"email": email, "password": password, "accept_terms": terms}
    )


async def login(client, email="user@example.com", password=PASSWORD):
    return await client.post("/api/v1/auth/login", json={"email": email, "password": password})


def bearer(response) -> dict[str, str]:
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


# --- registration -----------------------------------------------------------------------------------------------------


async def test_register_logs_in(api, db):
    r = await register(api)
    assert r.status_code == 201
    body = r.json()
    assert body["token_type"] == "bearer" and body["expires_in"] > 0
    assert body["user"]["email"] == "user@example.com" and body["user"]["role"] == "user"
    assert "password" not in r.text and "hash" not in r.text

    me = await api.get("/api/v1/me", headers=bearer(r))
    assert me.status_code == 200 and me.json()["email"] == "user@example.com"

    user = await db.scalar(select(User))
    assert user.password_hash.startswith("$argon2") and user.terms_accepted_at is not None


async def test_refresh_cookie_flags(api):
    r = await register(api)
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("refresh_token=")
    assert "HttpOnly" in cookie and "Path=/api/v1/auth" in cookie and "SameSite=lax" in cookie
    assert "Secure" not in cookie  # only in production (HTTPS)
    assert "refresh_token" not in r.text  # never in the body


async def test_refresh_token_is_stored_hashed(api, db):
    r = await register(api)
    raw = r.cookies["refresh_token"]
    row = await db.scalar(select(RefreshToken))
    assert row.token_hash != raw and raw not in row.token_hash and len(row.token_hash) == 64


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"password": "short"}, "PASSWORD_LENGTH"),
        ({"password": "x" * 129}, "VALIDATION_ERROR"),
        ({"email": "not-an-email"}, "INVALID_EMAIL"),
        ({"terms": False}, "TERMS_NOT_ACCEPTED"),
    ],
)
async def test_register_validation(api, kwargs, code):
    r = await register(api, **kwargs)
    assert r.status_code == 422 and r.json()["code"] == code


async def test_register_duplicate_email_ignores_case(api):
    assert (await register(api, email="a@x.io")).status_code == 201
    r = await register(api, email="A@X.IO")
    assert (r.status_code, r.json()["code"]) == (409, "EMAIL_TAKEN")


async def test_register_is_limited_per_ip(api):
    for i in range(auth.REGISTER_ATTEMPTS):
        assert (await register(api, email=f"u{i}@x.io")).status_code == 201
    r = await register(api, email="one-more@x.io")
    assert (r.status_code, r.json()["code"]) == (429, "TOO_MANY_ATTEMPTS")


# --- login ------------------------------------------------------------------------------------------------------------


async def test_login_and_failures_look_the_same(api, db):
    await register(api)
    ok = await login(api)
    assert ok.status_code == 200 and ok.json()["user"]["last_login_at"] is not None

    wrong = await login(api, password="wrong password")
    unknown = await login(api, email="nobody@example.com")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() and wrong.json()["code"] == "INVALID_CREDENTIALS"

    db.add(User(email="tg@example.com"))  # e.g. a Telegram-only user: no password at all
    await db.commit()
    assert (await login(api, email="tg@example.com")).json() == wrong.json()


async def test_login_blocked_user(api, db):
    await register(api)
    user = await db.scalar(select(User))
    user.status = UserStatus.BLOCKED
    await db.commit()
    r = await login(api)
    assert (r.status_code, r.json()["code"]) == (403, "USER_BLOCKED")


async def test_login_throttle_blocks_even_the_right_password(api):
    await register(api)
    for _ in range(auth.LOGIN_ATTEMPTS):
        assert (await login(api, password="nope nope nope")).status_code == 401
    r = await login(api)  # correct password, but the e-mail is locked for a while
    assert (r.status_code, r.json()["code"]) == (429, "TOO_MANY_ATTEMPTS")


async def test_successful_login_resets_email_counter(api):
    await register(api)
    for _ in range(auth.LOGIN_ATTEMPTS - 1):
        await login(api, password="nope nope nope")
    assert (await login(api)).status_code == 200
    assert (await login(api, password="nope nope nope")).status_code == 401  # not locked: the counter started over


# --- refresh and logout -----------------------------------------------------------------------------------------------


async def test_refresh_rotates_the_cookie(api, db):
    first = await register(api)
    old = api.cookies["refresh_token"]
    r = await api.post("/api/v1/auth/refresh")
    assert r.status_code == 200 and r.json()["user"]["email"] == "user@example.com"
    assert api.cookies["refresh_token"] != old
    assert (await api.get("/api/v1/me", headers=bearer(r))).status_code == 200
    assert (await api.get("/api/v1/me", headers=bearer(first))).status_code == 200  # access tokens live on their own
    rows = list(await db.scalars(select(RefreshToken).order_by(RefreshToken.id)))
    assert len(rows) == 2 and rows[0].revoked_at is not None and rows[1].revoked_at is None
    assert rows[0].family_id == rows[1].family_id


async def test_refresh_without_cookie(api):
    r = await api.post("/api/v1/auth/refresh")
    assert (r.status_code, r.json()["code"]) == (401, "REFRESH_INVALID")
    assert "refresh_token=" in r.headers["set-cookie"] and "Max-Age=0" in r.headers["set-cookie"]


async def test_reused_refresh_token_revokes_the_whole_login(api, db):
    await register(api)
    stolen = api.cookies["refresh_token"]
    await api.post("/api/v1/auth/refresh")  # the owner rotates; `stolen` is now an old token
    row = await db.scalar(select(RefreshToken).where(RefreshToken.revoked_at.is_not(None)))
    row.revoked_at = datetime.now(UTC) - timedelta(minutes=5)  # long enough ago to not be a race
    await db.commit()

    thief = api.new()
    thief.cookies.set("refresh_token", stolen, path="/api/v1/auth")
    assert (await thief.post("/api/v1/auth/refresh")).status_code == 401
    # the owner's newest token died with the family
    r = await api.post("/api/v1/auth/refresh")
    assert (r.status_code, r.json()["code"]) == (401, "REFRESH_INVALID")
    assert await db.scalar(select(RefreshToken).where(RefreshToken.revoked_at.is_(None))) is None
    await thief.aclose()


async def test_recent_reuse_is_a_race_not_theft(api, db):
    await register(api)
    old = api.cookies["refresh_token"]
    await api.post("/api/v1/auth/refresh")  # rotated just now
    second_tab = api.new()
    second_tab.cookies.set("refresh_token", old, path="/api/v1/auth")
    assert (await second_tab.post("/api/v1/auth/refresh")).status_code == 401
    assert (await api.post("/api/v1/auth/refresh")).status_code == 200  # the login survives
    await second_tab.aclose()


async def test_expired_refresh_token(api, db):
    await register(api)
    row = await db.scalar(select(RefreshToken))
    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    assert (await api.post("/api/v1/auth/refresh")).json()["code"] == "REFRESH_INVALID"


async def test_refresh_of_blocked_user(api, db):
    await register(api)
    user = await db.scalar(select(User))
    user.status = UserStatus.BLOCKED
    await db.commit()
    assert (await api.post("/api/v1/auth/refresh")).status_code == 401


async def test_logout_ends_the_login(api):
    await register(api)
    r = await api.post("/api/v1/auth/logout")
    assert r.status_code == 204 and "Max-Age=0" in r.headers["set-cookie"]
    old = api.cookies.get("refresh_token")
    assert old is None
    assert (await api.post("/api/v1/auth/logout")).status_code == 204  # without a cookie it is still fine


async def test_logged_out_token_does_not_refresh(api):
    await register(api)
    token = api.cookies["refresh_token"]
    await api.post("/api/v1/auth/logout")
    api.cookies.set("refresh_token", token, path="/api/v1/auth")
    assert (await api.post("/api/v1/auth/refresh")).status_code == 401


# --- change password --------------------------------------------------------------------------------------------------


async def test_change_password(api):
    r = await register(api)
    other = api.new()  # a second device logged in with the same account
    await other.post("/api/v1/auth/login", json={"email": "user@example.com", "password": PASSWORD})

    body = {"current_password": PASSWORD, "new_password": "brand new pass"}
    changed = await api.post("/api/v1/auth/change-password", json=body, headers=bearer(r))
    assert changed.status_code == 200 and changed.json()["access_token"]

    assert (await login(api, password=PASSWORD)).status_code == 401
    assert (await login(api, password="brand new pass")).status_code == 200
    assert (await other.post("/api/v1/auth/refresh")).status_code == 401  # the other device is logged out
    assert (await api.post("/api/v1/auth/refresh")).status_code == 200  # this one continues
    await other.aclose()


async def test_change_password_checks(api):
    r = await register(api)
    wrong = await api.post(
        "/api/v1/auth/change-password",
        json={"current_password": "not mine", "new_password": "brand new pass"},
        headers=bearer(r),
    )
    assert (wrong.status_code, wrong.json()["code"]) == (422, "WRONG_PASSWORD")
    weak = await api.post(
        "/api/v1/auth/change-password", json={"current_password": PASSWORD, "new_password": "short"}, headers=bearer(r)
    )
    assert weak.json()["code"] == "PASSWORD_LENGTH"
    anonymous = await api.post("/api/v1/auth/change-password", json={"current_password": "a", "new_password": "b"})
    assert anonymous.status_code == 401


async def test_old_hashes_still_verify(api, db):
    db.add(User(email="old@example.com", password_hash=hash_password("legacy password")))
    await db.commit()
    assert (await login(api, email="old@example.com", password="legacy password")).status_code == 200
