from telethon.tl.types import ChatAdminRights, ChatBannedRights

from app.services.telegram.rights import effective_rights


def banned(**flags: bool) -> ChatBannedRights:
    return ChatBannedRights(until_date=None, **flags)


def test_member_without_restrictions_can_send_everything() -> None:
    r = effective_rights(is_creator=False, admin_rights=None, default_banned=banned())
    assert r["send_text"] and r["send_media"] and r["embed_links"]
    assert r["is_admin"] is False and r["slowmode_applies"] is True


def test_default_restrictions_apply_to_member() -> None:
    r = effective_rights(is_creator=False, admin_rights=None, default_banned=banned(send_media=True, embed_links=True))
    assert r["send_text"] is True
    assert r["send_media"] is False and r["send_photos"] is False
    assert r["embed_links"] is False


def test_personal_restriction_overrides() -> None:
    r = effective_rights(
        is_creator=False, admin_rights=None, default_banned=banned(), user_banned=banned(send_messages=True)
    )
    assert r["send_text"] is False


def test_admin_ignores_default_restrictions_and_slowmode() -> None:
    r = effective_rights(
        is_creator=False,
        admin_rights=ChatAdminRights(pin_messages=False),
        default_banned=banned(send_messages=True, send_media=True),
    )
    assert r["send_text"] and r["send_media"]
    assert r["pin_messages"] is False
    assert r["is_admin"] is True and r["slowmode_applies"] is False


def test_creator_has_all_rights() -> None:
    r = effective_rights(is_creator=True, admin_rights=None, default_banned=banned(send_messages=True))
    assert all(r[k] for k in ("send_text", "send_media", "pin_messages"))
