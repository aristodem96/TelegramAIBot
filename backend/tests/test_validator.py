from datetime import UTC, datetime, timedelta

from app.core import tg_limits
from app.models import AccountChat, Chat, TgAccount
from app.models.enums import AccountStatus
from app.services.posting.formatting import parse_html
from app.services.posting.validator import preflight, validate_post

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
ALL_RIGHTS = {
    "send_text": True,
    "send_media": True,
    "send_photos": True,
    "send_videos": True,
    "send_docs": True,
    "send_audios": True,
    "send_gifs": True,
    "embed_links": True,
    "is_admin": False,
    "slowmode_applies": True,
}


def codes(result) -> set[str]:
    return {i.code for i in result.issues}


# ---- validate_post ----


def test_valid_text_post() -> None:
    p = parse_html("<b>Hello</b>")
    assert validate_post(p.text, p.entities, is_premium=False).ok


def test_empty_post() -> None:
    assert "EMPTY" in codes(validate_post("  ", [], is_premium=False))


def test_text_too_long() -> None:
    r = validate_post("x" * (tg_limits.REGULAR.text_length + 1), [], is_premium=True)
    assert "TEXT_TOO_LONG" in codes(r)


def test_caption_limit_depends_on_premium() -> None:
    caption = "x" * (tg_limits.REGULAR.caption_length + 10)
    media = [{"type": "photo", "size": 1000}]
    regular = validate_post(caption, [], media, is_premium=False)
    assert {"CAPTION_TOO_LONG", "CAPTION_FITS_PREMIUM"} <= codes(regular)
    assert validate_post(caption, [], media, is_premium=True).ok


def test_custom_emoji_requires_premium() -> None:
    p = parse_html('<tg-emoji emoji-id="1">🔥</tg-emoji> sale')
    assert "PREMIUM_REQUIRED" in codes(validate_post(p.text, p.entities, is_premium=False))
    assert validate_post(p.text, p.entities, is_premium=True).ok


def test_custom_emoji_fallback_strips_entities() -> None:
    p = parse_html('<b>a</b> <tg-emoji emoji-id="1">🔥</tg-emoji>')
    r = validate_post(p.text, p.entities, is_premium=False, premium_fallback=True)
    assert r.ok and "CUSTOM_EMOJI_REPLACED" in codes(r)
    assert [e["type"] for e in r.entities] == ["bold"]


def test_invalid_url_and_bounds() -> None:
    r = validate_post(
        "abc",
        [
            {"type": "text_url", "offset": 0, "length": 3, "url": "javascript:alert(1)"},
            {"type": "bold", "offset": 2, "length": 5},
        ],
        is_premium=False,
    )
    assert {"INVALID_URL", "ENTITY_BOUNDS"} <= codes(r)


def test_media_rules() -> None:
    big = tg_limits.REGULAR.file_size_bytes + 1
    assert "MEDIA_TOO_LARGE" in codes(validate_post("", [], [{"type": "video", "size": big}], is_premium=False))
    assert validate_post("", [], [{"type": "video", "size": big}], is_premium=True).ok
    mixed = [{"type": "photo", "size": 1}, {"type": "document", "size": 1}]
    assert "ALBUM_MIXED" in codes(validate_post("", [], mixed, is_premium=False))
    assert validate_post("", [], [{"type": "photo", "size": 1}, {"type": "video", "size": 1}], is_premium=False).ok
    too_many = [{"type": "photo", "size": 1}] * 11
    assert "ALBUM_TOO_BIG" in codes(validate_post("", [], too_many, is_premium=False))


# ---- preflight ----


def make(rights=None, slowmode=0, last_sent=None, status=AccountStatus.ACTIVE, paused_until=None, **link_kw):
    account = TgAccount(status=status, paused_until=paused_until)
    link = AccountChat(
        rights=ALL_RIGHTS if rights is None else rights,
        is_member=link_kw.get("is_member", True),
        is_admin=link_kw.get("is_admin", True),
        is_excluded=link_kw.get("is_excluded", False),
        last_sent_at=last_sent,
    )
    chat = Chat(slowmode_seconds=slowmode)
    return account, link, chat


def test_preflight_ok() -> None:
    assert preflight(*make(), "hello", [], now=NOW).ok


def test_preflight_rights() -> None:
    rights = ALL_RIGHTS | {"send_photos": False, "embed_links": False}
    r = preflight(*make(rights=rights), "see https://ex.com", [], [{"type": "photo", "size": 1}], now=NOW)
    assert {"MEDIA_FORBIDDEN", "LINKS_FORBIDDEN"} <= codes(r)
    r = preflight(*make(rights=ALL_RIGHTS | {"send_text": False}), "hi", [], now=NOW)
    assert "TEXT_FORBIDDEN" in codes(r)


def test_preflight_membership_and_exclusion() -> None:
    r = preflight(*make(is_member=False, is_excluded=True), "hi", [], now=NOW)
    assert {"NOT_MEMBER", "EXCLUDED"} <= codes(r)


def test_preflight_slow_mode_and_admin_bypass() -> None:
    r = preflight(*make(slowmode=60, last_sent=NOW - timedelta(seconds=20)), "hi", [], now=NOW)
    issue = next(i for i in r.issues if i.code == "SLOW_MODE")
    assert issue.params["retry_after"] == 41
    admin = ALL_RIGHTS | {"is_admin": True, "slowmode_applies": False}
    assert preflight(*make(rights=admin, slowmode=60, last_sent=NOW), "hi", [], now=NOW).ok


def test_preflight_account_state() -> None:
    assert "ACCOUNT_DEAD" in codes(preflight(*make(status=AccountStatus.DEAD), "hi", [], now=NOW))
    r = preflight(*make(paused_until=NOW + timedelta(seconds=30)), "hi", [], now=NOW)
    assert next(i for i in r.issues if i.code == "ACCOUNT_PAUSED").params["retry_after"] == 31


def test_preflight_requires_admin() -> None:
    assert "NOT_ADMIN" in codes(preflight(*make(is_admin=False), "hi", [], now=NOW))
