"""Post validation.

Two levels (docs/modules/posting.md):
- validate_post(): content vs Telegram limits and the sending account (Premium). Run on save and before sending.
- preflight(): post vs a concrete group for a concrete account (membership, rights, slow mode, pause).
  Run in the worker right before each send.

Issues carry a stable `code` (UI translates it) and `params` for the message.
"""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlparse

from app.core import tg_limits
from app.models import AccountChat, Chat, TgAccount
from app.models.enums import AccountStatus, ChatType
from app.services.posting.formatting import Entity, utf16_len, without_custom_emoji

MediaType = Literal["photo", "video", "document", "audio", "animation"]
Media = dict[str, Any]  # {"type": MediaType, "size": int, ...}

_ALLOWED_URL_SCHEMES = {"http", "https", "tg", "mailto"}
_RAW_LINK_RE = re.compile(r"(https?://|www\.|t\.me/|telegram\.me/)", re.IGNORECASE)
# Which media may be grouped together in one album.
_ALBUM_GROUPS: dict[str, str] = {"photo": "visual", "video": "visual", "document": "document", "audio": "audio"}
_MEDIA_RIGHT: dict[str, str] = {
    "photo": "send_photos",
    "video": "send_videos",
    "document": "send_docs",
    "audio": "send_audios",
    "animation": "send_gifs",
}


@dataclass(frozen=True)
class Issue:
    level: Literal["error", "warning"]
    code: str
    message: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class ValidationResult:
    issues: list[Issue] = field(default_factory=list)
    # Entities that will actually be sent (e.g. custom emoji removed for non-Premium with fallback enabled).
    entities: list[Entity] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str, **params: Any) -> None:
        self.issues.append(Issue("error", code, message, params))

    def warning(self, code: str, message: str, **params: Any) -> None:
        self.issues.append(Issue("warning", code, message, params))


def contains_links(text: str, entities: list[Entity]) -> bool:
    return any(e["type"] in ("url", "text_url") for e in entities) or bool(_RAW_LINK_RE.search(text))


def _validate_media(result: ValidationResult, media: list[Media], limits: tg_limits.MessageLimits) -> None:
    if len(media) > tg_limits.ALBUM_MAX_ITEMS:
        result.error(
            "ALBUM_TOO_BIG", "Too many media files in one post", count=len(media), max=tg_limits.ALBUM_MAX_ITEMS
        )
    for i, m in enumerate(media):
        type_ = m.get("type")
        if type_ not in _MEDIA_RIGHT:
            result.error("MEDIA_TYPE_INVALID", "Unsupported media type", index=i, type=type_)
            continue
        size = int(m.get("size") or 0)
        if type_ == "photo" and size > tg_limits.PHOTO_MAX_BYTES:
            result.error("PHOTO_TOO_LARGE", "Photo is larger than 10 MB, send it as a document", index=i, size=size)
        if size > limits.file_size_bytes:
            result.error("MEDIA_TOO_LARGE", "File is too large", index=i, size=size, max=limits.file_size_bytes)
    if len(media) > 1:
        groups = {_ALBUM_GROUPS.get(m.get("type", "")) for m in media}
        if None in groups:
            result.error("ALBUM_TYPE_INVALID", "GIF/animation cannot be part of an album")
        elif len(groups) > 1:
            result.error("ALBUM_MIXED", "Album can mix only photos with videos; documents and audio go separately")


def validate_post(
    text: str,
    entities: list[Entity],
    media: list[Media] | None = None,
    *,
    is_premium: bool,
    premium_fallback: bool = False,
) -> ValidationResult:
    media = media or []
    limits = tg_limits.limits_for(is_premium)
    result = ValidationResult(entities=list(entities))
    length = utf16_len(text)

    if not text.strip() and not media:
        result.error("EMPTY", "Post has no text and no media")

    max_len = limits.caption_length if media else limits.text_length
    if length > max_len:
        code = "CAPTION_TOO_LONG" if media else "TEXT_TOO_LONG"
        result.error(code, "Text is too long", length=length, max=max_len)
        if media and not is_premium and length <= tg_limits.PREMIUM.caption_length:
            result.warning("CAPTION_FITS_PREMIUM", "This caption length is allowed for Premium accounts only")

    if len(entities) > tg_limits.MAX_ENTITIES:
        result.warning("TOO_MANY_ENTITIES", "Too much formatting", count=len(entities), max=tg_limits.MAX_ENTITIES)

    for e in entities:
        if e["length"] <= 0 or e["offset"] < 0 or e["offset"] + e["length"] > length:
            result.error("ENTITY_BOUNDS", "Formatting is outside the text", entity=e)
        if e["type"] == "text_url":
            parsed = urlparse(e.get("url", ""))
            if parsed.scheme.lower() not in _ALLOWED_URL_SCHEMES or not (parsed.netloc or parsed.path):
                result.error("INVALID_URL", "Invalid link", url=e.get("url"))

    if any(e["type"] == "custom_emoji" for e in entities) and not limits.custom_emoji_allowed:
        if premium_fallback:
            result.entities = without_custom_emoji(entities)
            result.warning("CUSTOM_EMOJI_REPLACED", "Account has no Premium: custom emoji will be sent as regular")
        else:
            result.error("PREMIUM_REQUIRED", "Custom emoji require a Telegram Premium account")

    _validate_media(result, media, limits)
    return result


def preflight(
    account: TgAccount,
    link: AccountChat,
    chat: Chat,
    text: str,
    entities: list[Entity],
    media: list[Media] | None = None,
    now: datetime | None = None,
) -> ValidationResult:
    """Can `account` send this content to `chat` right now? Uses data from the last group sync."""
    now = now or datetime.now(UTC)
    media = media or []
    result = ValidationResult(entities=list(entities))

    if account.status == AccountStatus.DEAD:
        result.error("ACCOUNT_DEAD", "Account session is dead")
    elif account.status == AccountStatus.DISCONNECTED:
        result.error("ACCOUNT_DISCONNECTED", "Account is disconnected")
    elif account.paused_until and account.paused_until > now:
        retry = int((account.paused_until - now).total_seconds()) + 1
        result.error("ACCOUNT_PAUSED", "Account is paused (FloodWait)", retry_after=retry)

    if not link.is_member:
        result.error("NOT_MEMBER", "Account is not a member of the group anymore")
    if link.is_member and not link.is_admin:
        result.error("NOT_ADMIN", "Account is not an owner/admin of this chat")
    if link.is_excluded:
        result.error("EXCLUDED", "Group is excluded from sending for this account")

    rights = link.rights or {}
    if chat.type == ChatType.CHANNEL:
        if not chat.linked_chat_id or not rights.get("comments_enabled"):
            result.error("COMMENTS_DISABLED", "Comments are disabled in this channel")
        if rights.get("join_required"):
            result.error("JOIN_REQUIRED", "Account must join the discussion group to comment")
    if media:
        for type_ in {m.get("type") for m in media}:
            right = _MEDIA_RIGHT.get(type_ or "")
            if right and not rights.get(right, False):
                result.error("MEDIA_FORBIDDEN", "Group does not allow this media type", type=type_)
    elif not rights.get("send_text", False):
        result.error("TEXT_FORBIDDEN", "Account cannot send messages to this group")
    if contains_links(text, entities) and not rights.get("embed_links", False):
        result.error("LINKS_FORBIDDEN", "Group does not allow links")

    if rights.get("slowmode_applies", True) and chat.slowmode_seconds and link.last_sent_at:
        elapsed = (now - link.last_sent_at).total_seconds()
        if elapsed < chat.slowmode_seconds:
            retry = int(chat.slowmode_seconds - elapsed) + 1
            result.error("SLOW_MODE", "Slow mode: too early for the next message", retry_after=retry)
    return result


# Errors that will resolve by themselves: the publication should be retried later, not failed.
RETRYABLE_CODES = {"ACCOUNT_PAUSED", "SLOW_MODE"}
