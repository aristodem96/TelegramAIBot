"""MTProto proxies with an `ee` secret ("fake TLS") for Telethon, which speaks only plain and `dd` ones.

The proxy tells fake TLS from a real site by a TLS-looking handshake that only the holder of the secret can make: the
client sends a ClientHello whose "random" field is HMAC-SHA256(secret, hello) with the time folded in, the server
answers with a ServerHello whose own random is HMAC-SHA256(secret, client random + the whole answer), and after that
the usual obfuscated MTProto goes inside TLS "application data" records. Nothing is encrypted by TLS itself.

The protocol is that of the MTProxy / mtg / telemt servers. The shape of the code follows the MIT-licensed
TelethonFakeTLS by Ro0tz5 (https://github.com/Ro0tz5/telethon-faketls), which was read before this was written. It is
not installed: it keeps the ClientHello template in a class-level dictionary shared by every connection (two accounts
connecting at once would spoil each other's handshake) and it is unmaintained. Here all state is per connection."""

import asyncio
import hashlib
import hmac
import os
import secrets
import time
from typing import Any

from telethon.network.connection.tcpmtproxy import ConnectionTcpMTProxyRandomizedIntermediate

CLIENT_HELLO_SIZE = 517  # the whole record, header included: what real browsers send, and what the servers expect
SERVER_HELLO_SIZE = 127  # ServerHello record (5-byte header + 122)
CHANGE_CIPHER_APP = b"\x14\x03\x03\x00\x01\x01\x17\x03\x03"  # change-cipher-spec record, then the data record's header
MAX_RECORD = 16384 + 24
_P = 2**255 - 19


def split_secret(secret_hex: str) -> tuple[bytes, bytes]:
    """`ee` + 16 bytes of key + the domain (hex) -> (key, domain)."""
    data = bytes.fromhex(secret_hex)
    if data[:1] != b"\xee" or len(data) < 17:
        raise ValueError("not a fake-TLS secret")
    return data[1:17], data[17:]


def _x25519_like() -> bytes:
    """A number that is a valid x25519 coordinate (a square modulo p), as a browser's key share looks."""
    n = secrets.randbelow(_P)
    return ((n * n) % _P).to_bytes(32, "little")


def _ext(kind: int, body: bytes) -> bytes:
    return kind.to_bytes(2, "big") + len(body).to_bytes(2, "big") + body


def build_client_hello(key: bytes, domain: bytes, now: float | None = None) -> tuple[bytes, bytes, bytes]:
    """(the record to send, its random, its session id). The random carries the proof that we hold the secret."""
    session_id = os.urandom(32)
    sni = _ext(0x0000, (len(domain) + 3).to_bytes(2, "big") + b"\x00" + len(domain).to_bytes(2, "big") + domain)
    extensions = b"".join(
        [
            b"\x4a\x4a\x00\x00",  # a GREASE value, as Chrome sends
            sni,
            b"\x00\x17\x00\x00",  # extended master secret
            b"\xff\x01\x00\x01\x00",  # renegotiation info
            b"\x00\x0a\x00\x0a\x00\x08\xba\xba\x00\x1d\x00\x17\x00\x18",  # supported groups
            b"\x00\x0b\x00\x02\x01\x00",  # ec point formats
            b"\x00\x23\x00\x00",  # session ticket
            b"\x00\x10\x00\x0e\x00\x0c\x02h2\x08http/1.1",  # ALPN
            b"\x00\x05\x00\x05\x01\x00\x00\x00\x00",  # status request
            b"\x00\x0d\x00\x12\x00\x10\x04\x03\x08\x04\x04\x01\x05\x03\x08\x05\x05\x01\x08\x06\x06\x01",  # signatures
            b"\x00\x12\x00\x00",  # signed certificate timestamp
            b"\x00\x33\x00\x2b\x00\x29\xba\xba\x00\x01\x00\x00\x1d\x00\x20" + _x25519_like(),  # key share
            b"\x00\x2d\x00\x02\x01\x01",  # psk key exchange modes
            b"\x00\x2b\x00\x0b\x0a\x9a\x9a\x03\x04\x03\x03\x03\x02\x03\x01",  # supported versions
            b"\x00\x1b\x00\x03\x02\x00\x02",  # compress certificate
            b"\x1a\x1a\x00\x01\x00",  # a GREASE value
        ]
    )
    suites = (
        b"\xfa\xfa\x13\x01\x13\x02\x13\x03\xc0\x2b\xc0\x2f\xc0\x2c\xc0\x30"
        b"\xcc\xa9\xcc\xa8\xc0\x13\xc0\x14\x00\x9c\x00\x9d\x00\x2f\x00\x35"
    )

    def hello(random: bytes, padding: int) -> bytes:
        padding_ext = _ext(0x0015, b"\x00" * padding)
        body = (
            b"\x03\x03" + random + b"\x20" + session_id
            + len(suites).to_bytes(2, "big") + suites + b"\x01\x00"
            + (len(extensions) + len(padding_ext)).to_bytes(2, "big") + extensions + padding_ext
        )  # fmt: skip
        handshake = b"\x01" + len(body).to_bytes(3, "big") + body
        return b"\x16\x03\x01" + len(handshake).to_bytes(2, "big") + handshake

    padding = CLIENT_HELLO_SIZE - len(hello(b"\x00" * 32, 0))
    if padding < 0:
        raise ValueError("the domain of the secret is too long")
    zeroed = hello(b"\x00" * 32, padding)
    digest = hmac.new(key, zeroed, hashlib.sha256).digest()
    stamp = int(now if now is not None else time.time()).to_bytes(4, "little")
    random = digest[:28] + bytes(a ^ b for a, b in zip(stamp, digest[28:], strict=True))
    return hello(random, padding), random, session_id


def verify_server_hello(key: bytes, answer: bytes, client_random: bytes, session_id: bytes) -> bool:
    """Is the answer from a server that holds the secret (and echoes our session)? `answer` is everything the server
    sent before the first data: ServerHello, change-cipher-spec and the header + body of the first data record."""
    if len(answer) < SERVER_HELLO_SIZE + len(CHANGE_CIPHER_APP) + 2:
        return False
    if not answer.startswith(b"\x16\x03\x03") or answer[SERVER_HELLO_SIZE : SERVER_HELLO_SIZE + 9] != CHANGE_CIPHER_APP:
        return False
    if answer[44:76] != session_id:  # the session id we sent comes back
        return False
    their = answer[11:43]
    zeroed = answer[:11] + b"\x00" * 32 + answer[43:]
    return hmac.compare_digest(their, hmac.new(key, client_random + zeroed, hashlib.sha256).digest())


class _Reader:
    """Hands out the payload of TLS data records as a plain byte stream; everything else is passed through."""

    def __init__(self, upstream: asyncio.StreamReader) -> None:
        self._up = upstream
        self._buf = bytearray()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._up, name)

    async def _record(self) -> bytes:
        while True:
            kind = await self._up.readexactly(1)
            if kind not in (b"\x14", b"\x17"):
                raise ConnectionError(f"unexpected TLS record type {kind.hex()} from the proxy")
            if await self._up.readexactly(2) != b"\x03\x03":
                raise ConnectionError("unexpected TLS version from the proxy")
            body = await self._up.readexactly(int.from_bytes(await self._up.readexactly(2), "big"))
            if kind == b"\x17":
                return body  # a change-cipher-spec record (0x14) carries nothing for us

    async def readexactly(self, n: int) -> bytes:
        while len(self._buf) < n:
            self._buf += await self._record()
        data = bytes(self._buf[:n])
        del self._buf[:n]
        return data

    async def read(self, n: int = -1) -> bytes:
        if not self._buf:
            self._buf += await self._record()
        take = len(self._buf) if n < 0 else min(n, len(self._buf))
        data = bytes(self._buf[:take])
        del self._buf[:take]
        return data


class _Writer:
    """Puts what is written into TLS data records."""

    def __init__(self, upstream: asyncio.StreamWriter) -> None:
        self._up = upstream

    def __getattr__(self, name: str) -> Any:
        return getattr(self._up, name)

    def write(self, data: bytes) -> None:
        for start in range(0, len(data), MAX_RECORD):
            chunk = data[start : start + MAX_RECORD]
            self._up.write(b"\x17\x03\x03" + len(chunk).to_bytes(2, "big") + chunk)


class ConnectionTcpMTProxyFakeTLS(ConnectionTcpMTProxyRandomizedIntermediate):
    """Connect through an MTProto proxy whose secret is `ee` + key + domain (hex)."""

    def __init__(
        self, ip: str, port: int, dc_id: int, *, loggers: Any, proxy: Any = None, local_addr: Any = None
    ) -> None:
        self._tls_key, self._tls_domain = split_secret(_as_hex(proxy[2]))
        super().__init__(
            ip, port, dc_id, loggers=loggers, proxy=(proxy[0], proxy[1], self._tls_key.hex()), local_addr=local_addr
        )

    async def _connect(self, timeout: float | None = None, ssl: Any = None) -> None:  # noqa: ASYNC109 - Telethon's signature
        # The proxy's own address (Telethon hands it over as ip / port): no SOCKS layer in between.
        self._reader, self._writer = await asyncio.wait_for(
            asyncio.open_connection(self._ip, self._port), timeout=timeout
        )
        hello, random, session_id = build_client_hello(self._tls_key, self._tls_domain)
        self._writer.write(hello)
        await self._writer.drain()
        head = await self._reader.readexactly(
            SERVER_HELLO_SIZE + len(CHANGE_CIPHER_APP) + 2
        )  # ServerHello, CCS, a data record's header
        body = await self._reader.readexactly(int.from_bytes(head[-2:], "big"))
        if not verify_server_hello(self._tls_key, head + body, random, session_id):
            self._writer.close()
            raise ConnectionError("the proxy did not answer as a fake-TLS server (wrong secret or not an ee proxy)")
        self._reader, self._writer = _Reader(self._reader), _Writer(self._writer)
        self._codec = self.packet_codec(self)
        self._init_conn()
        await self._writer.drain()


def _as_hex(secret: str) -> str:
    text = secret.strip()
    try:
        bytes.fromhex(text)
        return text
    except ValueError:
        import base64

        return base64.b64decode(text.replace("-", "+").replace("_", "/") + "=" * (-len(text) % 4)).hex()


def is_fake_tls(secret: str | None) -> bool:
    """Is this stored MTProto secret an `ee` one?"""
    if not secret:
        return False
    try:
        return bytes.fromhex(_as_hex(secret))[:1] == b"\xee"
    except ValueError:
        return False
