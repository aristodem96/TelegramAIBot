"""Conversion of Telethon `.session` (SQLite) files to StringSession. Pure, no network."""

import sqlite3
import tempfile
from pathlib import Path

from telethon.sessions import SQLiteSession, StringSession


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


def string_to_session(value: str) -> StringSession:
    return StringSession(value)
