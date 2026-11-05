import os
from pathlib import Path

import pytest
from telethon.crypto import AuthKey
from telethon.sessions import SQLiteSession, StringSession

from app.services.telegram.client import ProxyConfig, decrypt_proxy, encrypt_proxy
from app.services.telegram.sessions import InvalidSessionFile, session_file_to_string


def _make_session_file(tmp_path: Path, with_key: bool = True) -> bytes:
    path = tmp_path / "acc.session"
    s = SQLiteSession(str(path))
    s.set_dc(2, "149.154.167.51", 443)
    if with_key:
        s.auth_key = AuthKey(os.urandom(256))
    s.save()
    s.close()
    return path.read_bytes()


def test_session_file_to_string_keeps_dc_and_key(tmp_path: Path) -> None:
    data = _make_session_file(tmp_path)
    string = session_file_to_string(data)

    original = SQLiteSession(str(tmp_path / "acc.session"))
    restored = StringSession(string)
    assert restored.dc_id == 2
    assert restored.server_address == "149.154.167.51"
    assert restored.auth_key.key == original.auth_key.key
    original.close()


def test_session_without_auth_key_rejected(tmp_path: Path) -> None:
    with pytest.raises(InvalidSessionFile):
        session_file_to_string(_make_session_file(tmp_path, with_key=False))


def test_non_sqlite_rejected() -> None:
    with pytest.raises(InvalidSessionFile):
        session_file_to_string(b"not a session")


def test_proxy_roundtrip_and_kwargs() -> None:
    proxy = ProxyConfig(type="socks5", host="1.2.3.4", port=1080, username="u", password="p")
    assert decrypt_proxy(encrypt_proxy(proxy)) == proxy
    assert proxy.client_kwargs()["proxy"]["proxy_type"] == "socks5"

    mt = ProxyConfig(type="mtproto", host="h", port=443, secret="ee00")
    assert mt.client_kwargs()["proxy"] == ("h", 443, "ee00")
