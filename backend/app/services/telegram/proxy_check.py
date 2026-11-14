"""Is this proxy fit for a Telegram account? A check before an account is put behind it (owner 2026-11-14: accounts
behind a cheap datacenter proxy kept dying, those without a proxy did not).

What is looked at: the exit IP seen from outside (asked THROUGH the proxy, so nothing but the proxy's own address is
revealed), where it is and whether it is a datacenter / a known proxy, whether the IP stays the same between requests
(a rotating one gets sessions killed), and whether a Telegram data center can be reached through it (a real MTProto
handshake without any login). MTProto proxies cannot carry an HTTP request: only the handshake is tried."""

import asyncio
import ipaddress
import json
import socket
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from urllib.parse import quote

from python_socks import ProxyError, ProxyTimeoutError
from python_socks.async_.asyncio import Proxy

from app.services.telegram.client import ProxyConfig, build_client

PROBE_HOST = "ip-api.com"  # plain HTTP: asked through the proxy, it answers about the caller's own address
PROBE_PATH = "/json/?fields=status,message,country,countryCode,regionName,city,isp,org,as,mobile,proxy,hosting,query"
PROBES = 3
PROBE_GAP = 6.0  # seconds between two asks: a rotating proxy changes its address between them
TIMEOUT = 15.0
SLOW_MS = 1500  # to a Telegram data center: slower than this makes every request feel slow

Probe = Callable[[ProxyConfig], Awaitable[dict]]
Handshake = Callable[[ProxyConfig], Awaitable[int]]


@dataclass(slots=True)
class ProxyCheck:
    type: str
    exit_ip: str | None = None
    country: str | None = None
    city: str | None = None
    org: str | None = None
    hosting: bool | None = None  # a datacenter / hosting network (not a home or mobile one)
    mobile: bool | None = None
    known_proxy: bool | None = None  # listed as a proxy / VPN exit
    rotates: bool | None = None  # the exit address changed between the asks
    exit_ips: list[str] = field(default_factory=list)
    telegram_ok: bool = False
    telegram_ms: int | None = None
    notes: list[str] = field(default_factory=list)  # codes the panel translates
    ok: bool = False  # nothing in the way: reachable, Telegram answers, no red flag


def public_host(host: str) -> bool:
    """A proxy address must be on the public internet: a form that makes the server knock on its own network
    (localhost, the database, other containers) is not a proxy check."""
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return False
    return bool(infos)


def _url(config: ProxyConfig) -> str:
    auth = f"{quote(config.username, safe='')}:{quote(config.password or '', safe='')}@" if config.username else ""
    return f"{config.type}://{auth}{config.host}:{config.port}"


async def probe_exit(config: ProxyConfig) -> dict:
    """One plain HTTP request through the proxy (a new connection every time): what the world sees of the proxy."""
    proxy = Proxy.from_url(_url(config), rdns=True)
    sock = await asyncio.wait_for(proxy.connect(dest_host=PROBE_HOST, dest_port=80), TIMEOUT)
    reader, writer = await asyncio.open_connection(host=None, port=None, sock=sock)
    try:
        request = f"GET {PROBE_PATH} HTTP/1.1\r\nHost: {PROBE_HOST}\r\nUser-Agent: curl/8\r\nConnection: close\r\n\r\n"
        writer.write(request.encode())
        raw = await asyncio.wait_for(reader.read(-1), TIMEOUT)
    finally:
        writer.close()
    body = raw.partition(b"\r\n\r\n")[2].decode(errors="replace")
    data = json.loads(body[body.index("{") : body.rindex("}") + 1])
    if data.get("status") != "success":
        raise ValueError(data.get("message") or "the probe service refused")
    return data


async def telegram_handshake(config: ProxyConfig) -> int:
    """Milliseconds for a real MTProto connection to a Telegram data center through the proxy (no login)."""
    client = build_client(None, proxy=config)
    started = time.monotonic()
    try:
        await asyncio.wait_for(client.connect(), TIMEOUT * 2)
        if not client.is_connected():
            raise ConnectionError("not connected")
    finally:
        await client.disconnect()
    return int((time.monotonic() - started) * 1000)


def _why(exc: BaseException) -> str:
    if isinstance(exc, ProxyTimeoutError | TimeoutError):
        return "TIMEOUT"
    if isinstance(exc, ProxyError):
        text = str(exc).lower()
        return "AUTH_FAILED" if "auth" in text or "username" in text or "password" in text else "PROXY_ERROR"
    return "UNREACHABLE"


async def check(
    config: ProxyConfig, *, probe: Probe = probe_exit, handshake: Handshake = telegram_handshake, gap: float = PROBE_GAP
) -> ProxyCheck:
    """Never raises: what went wrong is a note in the answer."""
    out = ProxyCheck(type=config.type)
    if config.type != "mtproto":
        for i in range(PROBES):
            try:
                data = await probe(config)
            except Exception as exc:  # noqa: BLE001 - any failure of the proxy is a finding
                out.notes.append(_why(exc))
                break
            ip = str(data.get("query") or "")
            if ip:
                out.exit_ips.append(ip)
            if i == 0:
                out.exit_ip, out.country, out.city = ip or None, data.get("country"), data.get("city")
                out.org = data.get("org") or data.get("isp")
                out.hosting, out.mobile, out.known_proxy = data.get("hosting"), data.get("mobile"), data.get("proxy")
            if i < PROBES - 1:
                await asyncio.sleep(gap)
        out.exit_ips = list(dict.fromkeys(out.exit_ips))
        if out.exit_ips:
            out.rotates = len(out.exit_ips) > 1
    reached = bool(out.exit_ips) or config.type == "mtproto"  # HTTP-over-proxy being refused is not "no Telegram"
    try:
        out.telegram_ms = await handshake(config)
        out.telegram_ok = True
    except Exception as exc:  # noqa: BLE001
        if reached or not out.notes:
            out.notes.append("NO_TELEGRAM")
        if config.type == "mtproto":
            out.notes.append(_why(exc))
    if out.rotates:
        out.notes.append("ROTATING")
    if out.hosting:
        out.notes.append("DATACENTER")
    if out.known_proxy:
        out.notes.append("KNOWN_PROXY")
    if out.telegram_ms is not None and out.telegram_ms > SLOW_MS:
        out.notes.append("SLOW")
    red = {
        "ROTATING",
        "DATACENTER",
        "KNOWN_PROXY",
        "NO_TELEGRAM",
        "TIMEOUT",
        "AUTH_FAILED",
        "PROXY_ERROR",
        "UNREACHABLE",
    }
    out.ok = out.telegram_ok and not (red & set(out.notes))
    return out
