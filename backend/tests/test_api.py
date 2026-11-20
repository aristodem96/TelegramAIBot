from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI

from app.api.errors import ApiError, register_exception_handlers
from app.core.security import TokenError, create_access_token, decode_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import AccountChat, Chat, TgAccount, User
from app.models.enums import AccountStatus, ChatType, UserStatus
from app.services.ai.generator import AiError
from app.services.posting.campaigns import CampaignError
from app.services.posting.posts import PostError
from app.services.telegram.accounts import AccountError
from app.services.telegram.client import ProxyConfig, encrypt_proxy

PUBLIC_PATHS = {
    "/api/v1/auth/register",
    "/api/v1/auth/login",
    "/api/v1/auth/refresh",
    "/api/v1/auth/logout",
    "/api/v1/auth/telegram",  # signed by Telegram, not by a token
    "/api/v1/auth/telegram/config",
    "/api/v1/auth/google",  # signed by Google, not by a token (ADR-059)
    "/api/v1/auth/google/config",
    "/api/v1/auth/email/verify",  # e-mail confirmation and password reset by the code from a letter (ADR-053)
    "/api/v1/auth/email/resend",
    "/api/v1/auth/password/forgot",
    "/api/v1/auth/password/reset",
    "/api/v1/billing/plans",  # the landing page shows the prices (ADR-032)
}


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://t")


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db):
    """Two users; user A has two accounts (one with 2 chats, one in a different status), user B has one."""
    a = User(email="a@example.com")
    b = User(email="b@example.com")
    db.add_all([a, b])
    await db.flush()

    def acc(user: User, tg_id: int, **kw) -> TgAccount:
        return TgAccount(user_id=user.id, tg_user_id=tg_id, session_enc="SECRET-SESSION", **kw)

    a1 = acc(
        a,
        1,
        first_name="A1",
        api_id=1,
        api_hash_enc="SECRET-HASH",
        proxy_enc=encrypt_proxy(
            ProxyConfig(type="socks5", host="10.0.0.1", port=1080, username="u", password="SECRET-PROXY")
        ),
    )
    a2 = acc(a, 2, first_name="A2", status=AccountStatus.PAUSED)
    b1 = acc(b, 3, first_name="B1")
    db.add_all([a1, a2, b1])
    await db.flush()
    chats = [Chat(tg_chat_id=-100 - i, type=ChatType.GROUP, title=f"g{i}") for i in range(3)]
    db.add_all(chats)
    await db.flush()
    db.add_all(
        [
            AccountChat(account_id=a1.id, chat_id=chats[0].id),
            AccountChat(account_id=a1.id, chat_id=chats[1].id),
            AccountChat(account_id=a1.id, chat_id=chats[2].id, is_member=False),
            AccountChat(account_id=b1.id, chat_id=chats[0].id),
        ]
    )
    await db.commit()

    app = create_app()

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    async with _client(app) as client:
        yield client, a, b, a1, a2, b1


# --- tokens ---------------------------------------------------------------------------------------------------------


def test_token_roundtrip():
    claims = decode_access_token(create_access_token(7, "user"))
    assert (claims.user_id, claims.role) == (7, "user")


def test_token_tampered_and_garbage():
    token = create_access_token(7, "user")
    for bad in (token[:-2] + "xx", "garbage", ""):
        with pytest.raises(TokenError) as exc:
            decode_access_token(bad)
        assert not exc.value.expired


def test_token_expired():
    old = datetime.now(UTC) - timedelta(days=1)
    with pytest.raises(TokenError) as exc:
        decode_access_token(create_access_token(7, "user", now=old))
    assert exc.value.expired


def test_token_of_other_type_rejected():
    import jwt

    from app.core.config import get_settings

    payload = {"sub": "7", "typ": "refresh", "exp": datetime.now(UTC) + timedelta(hours=1)}
    token = jwt.encode(payload, get_settings().jwt_secret.get_secret_value(), algorithm="HS256")
    with pytest.raises(TokenError):
        decode_access_token(token)


# --- authentication -------------------------------------------------------------------------------------------------


async def test_no_token_is_401_in_error_format(world):
    client, *_ = world
    r = await client.get("/api/v1/me")
    assert r.status_code == 401
    assert r.json() == {"code": "UNAUTHORIZED", "message": "Authentication required", "params": {}}
    assert r.headers["www-authenticate"] == "Bearer"


async def test_invalid_and_expired_token(world):
    client, a, *_ = world
    r = await client.get("/api/v1/me", headers={"Authorization": "Bearer nonsense"})
    assert (r.status_code, r.json()["code"]) == (401, "TOKEN_INVALID")
    old = create_access_token(a.id, "user", now=datetime.now(UTC) - timedelta(days=1))
    r = await client.get("/api/v1/me", headers={"Authorization": f"Bearer {old}"})
    assert (r.status_code, r.json()["code"]) == (401, "TOKEN_EXPIRED")


async def test_token_of_deleted_user_is_invalid(world):
    client, *_ = world
    r = await client.get("/api/v1/me", headers={"Authorization": f"Bearer {create_access_token(99999, 'user')}"})
    assert (r.status_code, r.json()["code"]) == (401, "TOKEN_INVALID")


async def test_blocked_user_is_403(world, db):
    client, a, *_ = world
    a.status = UserStatus.BLOCKED
    await db.commit()
    r = await client.get("/api/v1/me", headers=_auth(a))
    assert (r.status_code, r.json()["code"]) == (403, "USER_BLOCKED")


async def test_me(world):
    client, a, *_ = world
    r = await client.get("/api/v1/me", headers=_auth(a))
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == a.id and body["email"] == "a@example.com" and body["role"] == "user"
    assert "password_hash" not in body


# --- accounts: isolation, paging, no secrets --------------------------------------------------------------------------


async def test_list_returns_only_own_accounts(world):
    client, a, b, a1, a2, b1 = world
    r = await client.get("/api/v1/accounts", headers=_auth(a))
    body = r.json()
    assert [x["id"] for x in body["items"]] == [a1.id, a2.id]
    assert body["total"] == 2
    r = await client.get("/api/v1/accounts", headers=_auth(b))
    assert [x["id"] for x in r.json()["items"]] == [b1.id]


async def test_list_counts_only_member_chats_and_flags(world):
    client, a, _, a1, a2, _ = world
    items = {x["id"]: x for x in (await client.get("/api/v1/accounts", headers=_auth(a))).json()["items"]}
    assert items[a1.id]["chats_count"] == 2  # the third link is not a membership
    assert items[a1.id]["has_own_api"] is True and items[a1.id]["has_proxy"] is True
    assert items[a2.id]["chats_count"] == 0
    assert items[a2.id]["has_own_api"] is False and items[a2.id]["has_proxy"] is False


async def test_list_paging_and_status_filter(world):
    client, a, _, a1, a2, _ = world
    r = await client.get("/api/v1/accounts", params={"limit": 1, "offset": 1}, headers=_auth(a))
    body = r.json()
    assert [x["id"] for x in body["items"]] == [a2.id]
    assert (body["total"], body["limit"], body["offset"]) == (2, 1, 1)
    r = await client.get("/api/v1/accounts", params={"status": "paused"}, headers=_auth(a))
    assert [x["id"] for x in r.json()["items"]] == [a2.id]


async def test_get_account_foreign_and_missing_are_the_same_404(world):
    client, a, _, a1, _, b1 = world
    assert (await client.get(f"/api/v1/accounts/{a1.id}", headers=_auth(a))).status_code == 200
    foreign = await client.get(f"/api/v1/accounts/{b1.id}", headers=_auth(a))
    missing = await client.get("/api/v1/accounts/999999", headers=_auth(a))
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json()["code"] == "NOT_FOUND"
    assert foreign.json() == missing.json()


async def test_responses_never_contain_secrets(world):
    client, a, _, a1, *_ = world
    one = await client.get(f"/api/v1/accounts/{a1.id}", headers=_auth(a))
    many = await client.get("/api/v1/accounts", headers=_auth(a))
    for r in (one, many):
        for secret in ("SECRET-SESSION", "SECRET-HASH", "SECRET-PROXY", "session_enc", "api_hash_enc", "proxy_enc"):
            assert secret not in r.text


# --- error format -----------------------------------------------------------------------------------------------------


async def test_validation_error_format_and_no_input_echo(world):
    client, a, *_ = world
    r = await client.get("/api/v1/accounts", params={"limit": 0, "status": "SECRET-INPUT"}, headers=_auth(a))
    body = r.json()
    assert r.status_code == 422 and body["code"] == "VALIDATION_ERROR"
    assert {tuple(f["loc"]) for f in body["params"]["fields"]} == {("query", "limit"), ("query", "status")}
    assert "SECRET-INPUT" not in r.text
    assert set(body) == {"code", "message", "params"}


async def test_account_id_must_be_integer(world):
    client, a, *_ = world
    r = await client.get("/api/v1/accounts/abc", headers=_auth(a))
    assert (r.status_code, r.json()["code"]) == (422, "VALIDATION_ERROR")


async def test_unknown_route_and_method(world):
    client, a, *_ = world
    r = await client.get("/api/v1/nothing", headers=_auth(a))
    assert (r.status_code, r.json()["code"]) == (404, "NOT_FOUND")
    r = await client.post("/api/v1/me", headers=_auth(a))
    assert (r.status_code, r.json()["code"]) == (405, "METHOD_NOT_ALLOWED")


async def test_service_and_unhandled_errors():
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/ai")
    async def ai():
        raise AiError("AI_RATE_LIMIT", "slow down")

    @app.get("/service")
    async def service():
        raise AccountError("Session is not authorized")

    @app.get("/api-error")
    async def api_error():
        raise ApiError(409, "CAMPAIGN_RUNNING", "Stop the campaign first", {"campaign_id": 5})

    @app.get("/conflict")
    async def conflict():
        raise PostError("in use", code="POST_IN_USE", kind="conflict", params={"count": 2})

    @app.get("/invalid")
    async def invalid():
        raise CampaignError("bad", code="INVALID_SCHEDULE")

    @app.get("/missing")
    async def missing():
        raise CampaignError("no post", code="POST_NOT_FOUND", kind="not_found", params={"ids": [4]})

    @app.get("/boom")
    async def boom():
        raise RuntimeError("secret internals")

    async with _client(app) as client:
        r = await client.get("/ai")
        assert (r.status_code, r.json()) == (400, {"code": "AI_RATE_LIMIT", "message": "slow down", "params": {}})
        r = await client.get("/service")
        assert (r.status_code, r.json()["code"], r.json()["message"]) == (
            400,
            "ACCOUNT_ERROR",
            "Session is not authorized",
        )
        r = await client.get("/api-error")
        assert (r.status_code, r.json()["params"]) == (409, {"campaign_id": 5})
        r = await client.get("/conflict")
        assert (r.status_code, r.json()) == (409, {"code": "POST_IN_USE", "message": "in use", "params": {"count": 2}})
        r = await client.get("/invalid")
        assert (r.status_code, r.json()["code"]) == (422, "INVALID_SCHEDULE")
        r = await client.get("/missing")
        assert (r.status_code, r.json()["params"]) == (404, {"ids": [4]})
        r = await client.get("/boom")
        assert r.status_code == 500
        assert r.json() == {"code": "INTERNAL_ERROR", "message": "Internal server error", "params": {}}
        assert "secret internals" not in r.text


# --- OpenAPI ----------------------------------------------------------------------------------------------------------


def test_openapi_is_ready_for_client_generation():
    schema = create_app().openapi()
    operations = [
        (path, method, op)
        for path, item in schema["paths"].items()
        for method, op in item.items()
        if path.startswith("/api/v1")
    ]
    assert operations
    ids = [op["operationId"] for _, _, op in operations]
    assert len(ids) == len(set(ids)), "operationId must be unique"
    assert {"get_me", "list_accounts", "get_account", "login", "refresh", "change_password"} <= set(ids)
    assert "ErrorResponse" in schema["components"]["schemas"]
    for path, method, op in operations:
        assert "401" in op["responses"], f"{method} {path} does not document the error body"
        assert op["responses"]["401"]["content"]["application/json"]["schema"]["$ref"].endswith("/ErrorResponse")
        if path not in PUBLIC_PATHS:
            assert op.get("security"), f"{method} {path} is not marked as requiring a token"
    fields = schema["components"]["schemas"]["AccountOut"]["properties"]
    assert not {"session_enc", "api_hash_enc", "proxy_enc", "device"} & set(fields)
