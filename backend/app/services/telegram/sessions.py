"""Conversion of Telethon `.session` (SQLite) files to StringSession. Pure, no network."""

import json
import re
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from telethon.sessions import SQLiteSession, StringSession

from app.services.telegram.client import DeviceInfo


class InvalidSessionFile(Exception):
    pass


def session_file_to_string(data: bytes) -> str:
    """Return StringSession string for raw bytes of a Telethon .session file.

    The temp file is removed afterwards: uploaded .session files are never kept on disk.
    """
    if not data.startswith(b"SQLite format 3\x00"):
        raise InvalidSessionFile("Not a Telethon .session file (expected SQLite database)")

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "upload.session"
        path.write_bytes(data)
        try:
            session = SQLiteSession(str(path))
        except sqlite3.DatabaseError as exc:
            raise InvalidSessionFile(f"Corrupted .session file: {exc}") from exc
        try:
            if session.auth_key is None or session.auth_key.key is None or not session.server_address:
                raise InvalidSessionFile("Session has no auth key — the account was never logged in")
            return StringSession.save(session)
        finally:
            session.close()


def string_to_session_file(session: str) -> bytes:
    """Raw bytes of a Telethon `.session` (SQLite) file for a StringSession (the reverse of `session_file_to_string`).
    The temp file is removed afterwards."""
    source = StringSession(session)
    if source.auth_key is None or not source.server_address:
        raise InvalidSessionFile("Session has no auth key")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "export.session"
        target = SQLiteSession(str(path))
        try:
            target.set_dc(source.dc_id, source.server_address, source.port)
            target.auth_key = source.auth_key
            target.save()
        finally:
            target.close()
        return path.read_bytes()


@dataclass
class SessionMeta:
    """Data from the .json that often accompanies a .session file (app credentials and device identity)."""

    api_id: int | None = None
    api_hash: str | None = None
    phone: str | None = None
    device: DeviceInfo | None = None


# Our field -> accepted keys in .json files from different tools.
_JSON_KEYS: dict[str, tuple[str, ...]] = {
    "api_id": ("app_id", "api_id"),
    "api_hash": ("app_hash", "api_hash"),
    "phone": ("phone",),
    "device_model": ("device", "device_model"),
    "system_version": ("sdk", "system_version"),
    "app_version": ("app_version",),
    # tdesktop-style .json: lang_pack = "tdesktop" (client name), lang_code = "es"; other tools put the language
    # into lang_pack. Only values that look like a language code are taken (see _LANG).
    "lang_code": ("lang_code", "lang_pack"),
    "system_lang_code": ("system_lang_code", "system_lang_pack"),
}
_LANG = re.compile(r"^[a-z]{2,3}([-_][A-Za-z0-9]{2,8})?$")
_LANG_FIELDS = {"lang_code", "system_lang_code"}


def parse_session_json(data: bytes) -> SessionMeta:
    try:
        raw = json.loads(data)
    except (ValueError, UnicodeDecodeError) as exc:
        raise InvalidSessionFile(f"Invalid .json file: {exc}") from exc
    if not isinstance(raw, dict):
        raise InvalidSessionFile("Invalid .json file: expected an object")

    def pick(field: str) -> Any:
        values = (raw[k] for k in _JSON_KEYS[field] if raw.get(k) not in (None, ""))
        if field in _LANG_FIELDS:
            values = (v for v in values if isinstance(v, str) and _LANG.match(v))
        return next(values, None)

    api_id = pick("api_id")
    try:
        api_id = int(api_id) if api_id is not None else None
    except (TypeError, ValueError) as exc:
        raise InvalidSessionFile("Invalid app_id in .json") from exc
    device = DeviceInfo(**{f: str(v) for f in DeviceInfo.model_fields if (v := pick(f)) is not None})
    return SessionMeta(
        api_id=api_id,
        api_hash=str(pick("api_hash")) if pick("api_hash") else None,
        phone=str(pick("phone")) if pick("phone") else None,
        device=device if device.client_kwargs() else None,
    )


def string_to_session(value: str) -> StringSession:
    return StringSession(value)
