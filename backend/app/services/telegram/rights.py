"""Effective send rights of an account in a group. Pure functions, no network."""

from typing import Any

from telethon.tl.types import ChatAdminRights, ChatBannedRights

# Our right name -> ChatBannedRights flags that forbid it (any of them set => forbidden).
_BANNED_FLAGS: dict[str, tuple[str, ...]] = {
    "send_text": ("send_messages", "send_plain"),
    "send_media": ("send_media",),
    "send_photos": ("send_media", "send_photos"),
    "send_videos": ("send_media", "send_videos"),
    "send_docs": ("send_media", "send_docs"),
    "send_audios": ("send_media", "send_audios"),
    "send_stickers": ("send_stickers",),
    "send_gifs": ("send_gifs",),
    "embed_links": ("embed_links",),
    "send_polls": ("send_polls",),
    "pin_messages": ("pin_messages",),
}

RIGHT_NAMES = tuple(_BANNED_FLAGS)


def can_send_text(chat_type: str, rights: dict[str, Any] | None) -> bool | None:
    """Text allowed for the account in the chat; None = unknown, or a channel (it takes comments, not messages)."""
    if chat_type == "channel" or not rights:
        return None
    value = rights.get("send_text")
    return None if value is None else bool(value)


def banned_rights_to_dict(rights: ChatBannedRights | None) -> dict[str, bool] | None:
    if rights is None:
        return None
    return {k: bool(v) for k, v in rights.to_dict().items() if k not in ("_", "until_date")}


def effective_rights(
    *,
    is_creator: bool,
    admin_rights: ChatAdminRights | None,
    default_banned: ChatBannedRights | None,
    user_banned: ChatBannedRights | None = None,
) -> dict[str, Any]:
    """Return {"send_text": bool, "send_media": bool, ..., "is_admin": bool, "slowmode_applies": bool}.

    Creator and admins are not affected by group default restrictions or slow mode.
    """
    if is_creator or admin_rights is not None:
        rights: dict[str, Any] = dict.fromkeys(RIGHT_NAMES, True)
        if not is_creator and admin_rights is not None:
            rights["pin_messages"] = bool(admin_rights.pin_messages)
        rights |= {"is_admin": True, "slowmode_applies": False}
        return rights

    def forbidden(flag: str) -> bool:
        return any(bool(getattr(r, flag, False)) for r in (default_banned, user_banned) if r is not None)

    rights = {name: not any(forbidden(f) for f in flags) for name, flags in _BANNED_FLAGS.items()}
    rights |= {"is_admin": False, "slowmode_applies": True}
    return rights
