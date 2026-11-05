import pytest
from cryptography.fernet import Fernet

from app.core import crypto, tg_limits


def test_encrypt_roundtrip() -> None:
    token = crypto.encrypt("1BVtsOK8Bu...string-session")
    assert token != "1BVtsOK8Bu...string-session"
    assert crypto.decrypt(token) == "1BVtsOK8Bu...string-session"


def test_decrypt_with_wrong_key_fails() -> None:
    foreign = Fernet(Fernet.generate_key()).encrypt(b"secret").decode()
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(foreign)


def test_limits_for_premium() -> None:
    assert tg_limits.limits_for(True).custom_emoji_allowed
    assert not tg_limits.limits_for(False).custom_emoji_allowed
    assert tg_limits.limits_for(True).caption_length > tg_limits.limits_for(False).caption_length
