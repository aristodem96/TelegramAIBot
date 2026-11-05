from pathlib import Path

import pytest

from app.core import tg_limits
from app.services.media import storage
from app.services.media.storage import detect_kind, post_media_item, save_media
from app.services.posting.validator import validate_post
from app.services.telegram.media_sender import album_captions


def test_detect_kind() -> None:
    assert detect_kind("a.jpg", "image/jpeg") == "photo"
    assert detect_kind("a.gif", "image/gif") == "animation"
    assert detect_kind("a.mp4", "video/mp4") == "video"
    assert detect_kind("a.mp3", "audio/mpeg") == "audio"
    assert detect_kind("a.pdf", "application/pdf") == "document"


def test_album_captions_on_first_item() -> None:
    captions, formatting = album_captions("hi", ["E"], 3)
    assert captions == ["hi", "", ""] and formatting == [["E"], [], []]


def test_large_photo_must_be_document() -> None:
    r = validate_post("", [], [{"type": "photo", "size": tg_limits.PHOTO_MAX_BYTES + 1}], is_premium=True)
    assert "PHOTO_TOO_LARGE" in {i.code for i in r.issues}


async def test_save_media_dedupes(db, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.models import User

    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    user = User(email="m@x.io")
    db.add(user)
    await db.flush()
    m1 = await save_media(db, user.id, "pic.png", b"\x89PNG data")
    m2 = await save_media(db, user.id, "copy.png", b"\x89PNG data")
    assert m1.id == m2.id and m1.kind == "photo"
    assert (tmp_path / m1.storage_key).read_bytes() == b"\x89PNG data"
    assert post_media_item(m1) == {"media_id": m1.id, "type": "photo", "size": 9, "filename": "pic.png"}
    doc = await save_media(db, user.id, "pic2.png", b"other", as_document=True)
    assert doc.kind == "document"
