"""Telegram message limits. Values marked VERIFY must be confirmed on a live account (docs/05-telegram-limits.md)."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MessageLimits:
    text_length: int
    caption_length: int
    file_size_bytes: int
    custom_emoji_allowed: bool


REGULAR = MessageLimits(
    text_length=4096,
    caption_length=1024,
    file_size_bytes=2 * 1024**3,
    custom_emoji_allowed=False,
)

PREMIUM = MessageLimits(
    text_length=4096,
    caption_length=2048,  # VERIFY
    file_size_bytes=4 * 1024**3,
    custom_emoji_allowed=True,
)

PHOTO_MAX_BYTES = 10 * 1024**2  # larger images must be sent as documents
ALBUM_MIN_ITEMS = 2
ALBUM_MAX_ITEMS = 10
MAX_ENTITIES = 100  # VERIFY


def limits_for(is_premium: bool) -> MessageLimits:
    return PREMIUM if is_premium else REGULAR


# Profile fields (bulk profile editing). VERIFY on live accounts.
FIRST_NAME_MAX = 64
LAST_NAME_MAX = 64
BIO_MAX = 70
BIO_MAX_PREMIUM = 140  # VERIFY
USERNAME_MIN, USERNAME_MAX = 5, 32  # letters, digits, "_"; starts with a letter


def bio_limit(is_premium: bool) -> int:
    return BIO_MAX_PREMIUM if is_premium else BIO_MAX


# Folders (ADR-042). The title limit was checked live on 2026-11-14; the chat counts: docs/05-telegram-limits.md.
FOLDER_TITLE_MAX = 12
FOLDER_CHATS = 100  # VERIFY
FOLDER_CHATS_PREMIUM = 200  # VERIFY


def folder_capacity(is_premium: bool) -> int:
    return FOLDER_CHATS_PREMIUM if is_premium else FOLDER_CHATS
