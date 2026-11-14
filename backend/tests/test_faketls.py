"""MTProto proxies with an `ee` (fake TLS) secret: the handshake, the records and a loopback against a server written
from the protocol description (the real proof is a connection through a real proxy)."""

import asyncio
import hashlib
import hmac
import logging
import os
import time

import pytest
from telethon.crypto import AESModeCTR

from app.services.telegram import faketls as ft
from app.services.telegram.client import ProxyConfig

KEY = bytes(range(16))
DOMAIN = b"ya.ru"
SECRET = "ee" + KEY.hex() + DOMAIN.hex()


def test_the_secret_is_split_into_the_key_and_the_domain() -> None:
    assert ft.split_secret(SECRET) == (KEY, DOMAIN)
    assert ft.is_fake_tls(SECRET) and not ft.is_fake_tls("dd" + KEY.hex()) and not ft.is_fake_tls(KEY.hex())
    assert ft.is_fake_tls(None) is False and ft.is_fake_tls("zz") is False
    with pytest.raises(ValueError):
        ft.split_secret("dd" + KEY.hex())


def test_the_client_hello_has_the_size_the_servers_expect_and_proves_the_secret() -> None:
    now = 1_800_000_000
    hello, random, session_id = ft.build_client_hello(KEY, DOMAIN, now=now)
    assert (
        len(hello) == ft.CLIENT_HELLO_SIZE and hello[:5] == b"\x16\x03\x01\x02\x00" and hello[5] == 1
    )  # a TLS ClientHello
    assert DOMAIN in hello and session_id in hello  # the SNI and the session id are in it
    # What a server does: zeros where the random was, HMAC the whole record, the time is in the last 4 bytes.
    at = hello.index(random)
    zeroed = hello[:at] + b"\x00" * 32 + hello[at + 32 :]
    digest = hmac.new(KEY, zeroed, hashlib.sha256).digest()
    assert random[:28] == digest[:28]
    stamp = int.from_bytes(bytes(a ^ b for a, b in zip(random[28:], digest[28:], strict=True)), "little")
    assert stamp == now
    other, _, _ = ft.build_client_hello(KEY, DOMAIN, now=now)
    assert other != hello  # a fresh session id and key share every time
    with pytest.raises(ValueError):
        ft.build_client_hello(KEY, b"x" * 400)  # a domain that does not fit


def server_answer(key: bytes, client_random: bytes, session_id: bytes, extra: int = 2600) -> bytes:
    """What an MTProxy / mtg answers: ServerHello (122 bytes of record), change-cipher-spec, a data record."""
    shares = b"\x00\x33\x00\x24\x00\x1d\x00\x20" + os.urandom(32) + b"\x00\x2b\x00\x02\x03\x04"
    body = b"\x02" + (118).to_bytes(3, "big") + b"\x03\x03" + b"\x00" * 32 + b"\x20" + session_id + b"\x13\x01\x00"
    body += len(shares).to_bytes(2, "big") + shares
    hello = b"\x16\x03\x03" + len(body).to_bytes(2, "big") + body
    assert len(hello) == ft.SERVER_HELLO_SIZE
    tail = b"\x14\x03\x03\x00\x01\x01\x17\x03\x03" + extra.to_bytes(2, "big") + os.urandom(extra)
    answer = hello + tail
    digest = hmac.new(key, client_random + answer, hashlib.sha256).digest()  # the random is zero while it is computed
    return answer[:11] + digest + answer[43:]


def test_only_a_server_with_the_secret_that_echoes_the_session_is_believed() -> None:
    _, random, session_id = ft.build_client_hello(KEY, DOMAIN)
    answer = server_answer(KEY, random, session_id)
    assert ft.verify_server_hello(KEY, answer, random, session_id)
    assert not ft.verify_server_hello(bytes(16), answer, random, session_id)  # another secret
    assert not ft.verify_server_hello(KEY, answer, random, os.urandom(32))  # not our session
    assert not ft.verify_server_hello(KEY, answer[:-1] + bytes([answer[-1] ^ 1]), random, session_id)  # tampered
    assert not ft.verify_server_hello(KEY, answer[:100], random, session_id)  # cut short
    assert not ft.verify_server_hello(KEY, b"HTTP/1.1 200 OK\r\n" * 20, random, session_id)  # an ordinary web server


async def test_a_full_connection_goes_through_the_handshake_and_carries_the_obfuscated_stream() -> None:
    """The mock server is written from the protocol: it checks the ClientHello, answers, then reads the obfuscation
    header from the first data record, reads what the client sends and answers in the other direction."""
    seen: dict = {}

    async def read_records(reader, n):
        """n payload bytes from TLS data records."""
        data = b""
        while len(data) < n:
            head = await reader.readexactly(5)
            assert head[:3] == b"\x17\x03\x03"
            data += await reader.readexactly(int.from_bytes(head[3:], "big"))
        return data

    async def serve(reader, writer):
        hello = await reader.readexactly(ft.CLIENT_HELLO_SIZE)
        random = hello[11:43]
        zeroed = hello[:11] + b"\x00" * 32 + hello[43:]
        assert hmac.compare_digest(random[:28], hmac.new(KEY, zeroed, hashlib.sha256).digest()[:28])
        writer.write(server_answer(KEY, random, hello[44:76]))
        header = await read_records(reader, 64)
        enc_key = hashlib.sha256(header[8:40] + KEY).digest()
        decryptor = AESModeCTR(enc_key, header[40:56])
        plain = decryptor.encrypt(header)  # the client's stream is CTR: decrypting is the same operation
        seen["tag"], seen["dc"] = plain[56:60], int.from_bytes(plain[60:62], "little", signed=True)
        seen["payload"] = decryptor.encrypt(await read_records(reader, 5))
        reversed_ = bytes(header[55:7:-1])
        encryptor = AESModeCTR(hashlib.sha256(reversed_[:32] + KEY).digest(), reversed_[32:48])
        message = encryptor.encrypt(b"pong!")
        writer.write(b"\x17\x03\x03" + len(message[:2]).to_bytes(2, "big") + message[:2])  # in two records
        writer.write(b"\x17\x03\x03" + len(message[2:]).to_bytes(2, "big") + message[2:])
        await writer.drain()
        await asyncio.sleep(0.2)
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    conn = ft.ConnectionTcpMTProxyFakeTLS(
        "127.0.0.1",
        port,
        2,
        loggers={"telethon.network.connection.connection": logging.getLogger("t")},
        proxy=("127.0.0.1", port, SECRET),
    )
    try:
        await conn._connect(timeout=5)
        conn._obfuscation.write(b"ping!")
        await conn._writer.drain()
        assert await conn._obfuscation.readexactly(5) == b"pong!"  # decoded, although it came in two records
        assert (
            seen["tag"] == b"\xdd\xdd\xdd\xdd" and seen["dc"] == 2
        )  # the usual MTProto obfuscation inside the records
        assert seen["payload"] == b"ping!"
    finally:
        conn._writer.close()
        server.close()
        await server.wait_closed()


async def test_a_server_that_is_not_a_fake_tls_proxy_is_refused_cleanly() -> None:
    async def serve(reader, writer):
        await reader.readexactly(ft.CLIENT_HELLO_SIZE)
        writer.write(b"HTTP/1.1 400 Bad Request\r\n" + b"x" * 200)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    conn = ft.ConnectionTcpMTProxyFakeTLS(
        "127.0.0.1",
        port,
        2,
        loggers={"telethon.network.connection.connection": logging.getLogger("t")},
        proxy=("127.0.0.1", port, SECRET),
    )
    try:
        with pytest.raises((ConnectionError, asyncio.IncompleteReadError)):
            await conn._connect(timeout=5)
    finally:
        server.close()
        await server.wait_closed()


def test_a_stored_ee_secret_picks_the_fake_tls_connection_and_others_do_not() -> None:
    fake = ProxyConfig(type="mtproto", host="203.0.113.9", port=443, secret=SECRET).client_kwargs()
    assert fake["connection"] is ft.ConnectionTcpMTProxyFakeTLS and fake["proxy"] == ("203.0.113.9", 443, SECRET)
    plain = ProxyConfig(type="mtproto", host="203.0.113.9", port=443, secret="dd" + KEY.hex()).client_kwargs()
    assert plain["connection"].__name__ == "ConnectionTcpMTProxyRandomizedIntermediate"
    assert time.time() > 0
