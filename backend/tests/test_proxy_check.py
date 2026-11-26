"""A proxy check before an account is put behind a proxy (owner 2026-11-14): datacenter, rotating, reachable."""

import httpx
import pytest
from python_socks import ProxyError

from app.api.deps import get_throttle
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import User
from app.services.auth import Throttle
from app.services.telegram import proxy_check as pc
from app.services.telegram.client import ProxyConfig

from tests.test_auth import FakeCounter  # isort: skip

SOCKS = ProxyConfig(type="socks5", host="203.0.113.9", port=1080, username="u", password="p")
MTPROTO = ProxyConfig(type="mtproto", host="203.0.113.9", port=443, secret="dd" + "ab" * 16)


def answer(ip="1.2.3.4", hosting=False, proxy=False, mobile=False, code="DE"):
    return {"status": "success", "query": ip, "country": "Germany", "countryCode": code, "city": "Frankfurt",
            "org": "Some Net", "hosting": hosting, "proxy": proxy, "mobile": mobile}  # fmt: skip


async def _offline(ip):
    raise httpx.ConnectError("no network in tests")


@pytest.fixture(autouse=True)
def no_lookups(monkeypatch):
    """ipinfo and the registry are never asked for real: a test that needs them passes its own."""
    monkeypatch.setattr(pc, "ipinfo", _offline)
    monkeypatch.setattr(pc, "registry", _offline)


def probes(*answers):
    queue = list(answers)

    async def probe(config):
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, BaseException):
            raise item
        return item

    return probe


async def reachable(config):
    return 400


async def refused(config):
    raise ConnectionError("closed")


async def test_a_good_proxy_has_a_stable_home_address_and_telegram_answers() -> None:
    r = await pc.check(SOCKS, probe=probes(answer()), handshake=reachable, gap=0)
    assert r.ok and r.notes == [] and r.exit_ips == ["1.2.3.4"] and r.rotates is False
    assert (r.country, r.city, r.telegram_ms) == ("Germany", "Frankfurt", 400)


async def test_a_datacenter_known_proxy_and_slow_answer_are_named() -> None:
    slow = lambda config: _ms(2400)  # noqa: E731
    r = await pc.check(SOCKS, probe=probes(answer(hosting=True, proxy=True)), handshake=slow, gap=0)
    assert not r.ok and r.notes == ["DATACENTER", "KNOWN_PROXY", "SLOW"]  # what the panel warns about


async def _ms(n):
    return n


async def test_the_place_comes_from_ipinfo_and_a_leased_block_is_named() -> None:
    async def new_york(ip):
        assert ip == "188.220.44.10"
        return {"country": "US", "city": "New York City", "org": "AS3561 CenturyLink Communications, LLC"}

    async def sky_leased(ip):
        return {"name": "SKY-LEASED-IPXO", "country": "US"}

    amsterdam = answer("188.220.44.10", code="NL")  # ip-api, behind on a leased block (seen 2026-11-27)
    r = await pc.check(SOCKS, probe=probes(amsterdam), handshake=reachable, place=new_york, record=sky_leased, gap=0)
    assert (r.country_code, r.city, r.other_country_code, r.leased) == ("US", "New York City", "NL", True)
    assert r.org.startswith("AS3561") and r.notes == ["GEO_MISMATCH", "LEASED"] and not r.ok  # leased is a red flag

    async def own_block(ip):
        return {"name": "DTAG-DIAL", "country": "DE"}

    async def frankfurt(ip):
        return {"country": "DE", "city": "Frankfurt am Main", "org": "AS3320 Deutsche Telekom AG"}

    r = await pc.check(SOCKS, probe=probes(answer()), handshake=reachable, place=frankfurt, record=own_block, gap=0)
    assert r.ok and r.notes == [] and r.leased is False and r.other_country_code is None
    r = await pc.check(SOCKS, probe=probes(answer()), handshake=reachable, gap=0)  # both lookups down: ip-api's place
    assert r.ok and (r.country, r.country_code, r.leased) == ("Germany", "DE", None)
    forged = answer("1.2.3.4/../../x")  # the answer came through the proxy: no such "address" goes into a lookup
    r = await pc.check(SOCKS, probe=probes(forged), handshake=reachable, place=frankfurt, record=own_block, gap=0)
    assert r.country_code == "DE" and r.city == "Frankfurt" and r.leased is None


async def test_a_rotating_proxy_is_caught_by_the_address_changing_between_asks() -> None:
    r = await pc.check(
        SOCKS, probe=probes(answer("1.1.1.1"), answer("2.2.2.2"), answer("3.3.3.3")), handshake=reachable, gap=0
    )
    assert not r.ok and r.rotates is True and r.exit_ips == ["1.1.1.1", "2.2.2.2", "3.3.3.3"] and "ROTATING" in r.notes


async def test_failures_of_the_proxy_are_findings_not_errors() -> None:
    wrong = ProxyError("Username and password authentication failure", error_code=5)
    r = await pc.check(SOCKS, probe=probes(wrong), handshake=refused, gap=0)
    assert not r.ok and "AUTH_FAILED" in r.notes and "NO_TELEGRAM" not in r.notes  # the proxy never let it through
    down = await pc.check(SOCKS, probe=probes(OSError("no route")), handshake=refused, gap=0)
    assert not down.ok and "UNREACHABLE" in down.notes
    silent = await pc.check(SOCKS, probe=probes(answer()), handshake=refused, gap=0)
    assert (
        not silent.ok and "NO_TELEGRAM" in silent.notes
    )  # the address is fine but Telegram does not answer through it


async def test_an_mtproto_proxy_is_tried_with_the_handshake_only() -> None:
    called = []

    async def never(config):
        called.append(config)
        return {}

    r = await pc.check(MTPROTO, probe=never, handshake=reachable, gap=0)
    assert r.ok and called == [] and r.exit_ip is None  # no HTTP through an MTProto proxy
    fake_tls = ProxyConfig(type="mtproto", host="203.0.113.9", port=443, secret="ee" + "ab" * 16 + "7777")
    r = await pc.check(fake_tls, probe=never, handshake=reachable, gap=0)
    assert r.ok and r.notes == []  # an `ee` (fake TLS) proxy is tried like any other: the handshake decides
    r = await pc.check(MTPROTO, probe=never, handshake=refused, gap=0)
    assert not r.ok and "NO_TELEGRAM" in r.notes


def test_only_public_addresses_may_be_tried(monkeypatch) -> None:
    import socket

    def fake(host, port):
        table = {
            "public.example": "8.8.8.8",
            "local.example": "127.0.0.1",
            "lan.example": "10.0.0.5",
            "meta.example": "169.254.169.254",
        }
        if host not in table:
            raise socket.gaierror("no such host")
        return [(2, 1, 6, "", (table[host], 0))]

    monkeypatch.setattr(pc.socket, "getaddrinfo", fake)
    assert pc.public_host("public.example")
    for bad in ("local.example", "lan.example", "meta.example", "nowhere.example"):
        assert not pc.public_host(bad), bad  # the server must not be made to knock on its own network


@pytest.fixture
async def world(db, monkeypatch):
    user = User(email="p@x.io")
    db.add(user)
    await db.commit()
    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_throttle] = lambda: Throttle(FakeCounter())
    monkeypatch.setattr(pc, "public_host", lambda host: host != "10.0.0.1")

    async def fake_check(config, **kw):
        return pc.ProxyCheck(type=config.type, exit_ip="9.9.9.9", country="Germany", hosting=True, telegram_ok=True,
                             telegram_ms=300, notes=["DATACENTER"])  # fmt: skip

    monkeypatch.setattr(pc, "check", fake_check)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    headers = {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}
    async with httpx.AsyncClient(transport=transport, base_url="http://t", headers=headers) as client:
        yield client


async def test_the_api_returns_the_findings_and_refuses_private_addresses(world) -> None:
    body = {"proxy": {"type": "socks5", "host": "203.0.113.9", "port": 1080, "username": "u", "password": "p"}}
    r = await world.post("/api/v1/accounts/proxy-check", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert (
        out["ok"] is False and out["notes"] == ["DATACENTER"] and out["hosting"] is True and out["exit_ip"] == "9.9.9.9"
    )
    assert "password" not in r.text and "203.0.113.9" not in r.text  # the proxy itself is not echoed back
    local = await world.post("/api/v1/accounts/proxy-check", json={"proxy": {**body["proxy"], "host": "10.0.0.1"}})
    assert local.status_code == 422 and local.json()["code"] == "PROXY_HOST_INVALID"
    needs_secret = await world.post(
        "/api/v1/accounts/proxy-check", json={"proxy": {"type": "mtproto", "host": "203.0.113.9", "port": 443}}
    )
    assert needs_secret.status_code == 422 and needs_secret.json()["code"] == "PROXY_SECRET_REQUIRED"


def test_an_mtproto_secret_is_accepted_in_the_forms_sellers_give_and_stored_as_hex() -> None:
    from app.services.telegram.client import normalize_mtproto_secret as norm

    plain = "ab" * 16
    assert norm(plain) == plain and norm(plain.upper()) == plain  # 16 bytes
    assert norm("dd" + plain) == "dd" + plain  # dd: randomized padding
    fake_tls = "ee" + plain + "676f6f676c652e636f6d"  # ee + 16 bytes + a domain
    assert norm(fake_tls) == fake_tls
    import base64

    raw = bytes.fromhex("dd" + plain)
    assert norm(base64.urlsafe_b64encode(raw).decode().rstrip("=")) == "dd" + plain  # base64url, as in t.me links
    for bad in ("", "zz", "abcd", "dd" + "ab" * 8, "ab" * 17):
        with pytest.raises(ValueError):
            norm(bad)


async def test_a_wrong_mtproto_secret_is_refused_when_it_is_saved_or_tried(world) -> None:
    body = {"proxy": {"type": "mtproto", "host": "203.0.113.9", "port": 443, "secret": "nonsense"}}
    r = await world.post("/api/v1/accounts/proxy-check", json=body)
    assert r.status_code == 422 and r.json()["code"] == "PROXY_SECRET_INVALID"
