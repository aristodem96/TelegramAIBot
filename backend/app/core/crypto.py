"""Symmetric encryption for secrets stored in the database (Telegram sessions, api_hash, proxy credentials)."""

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings


class DecryptionError(Exception):
    pass


@lru_cache
def _fernet() -> Fernet:
    return Fernet(get_settings().session_encryption_key.get_secret_value().encode())


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise DecryptionError("Cannot decrypt value: wrong key or corrupted data") from exc


def generate_key() -> str:
    return Fernet.generate_key().decode()
