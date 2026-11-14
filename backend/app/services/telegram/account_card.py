"""The account's profile as Telegram has it: name, bio, how many photos and the small avatar (shown on the account
card). Read on "Refresh", after the profile is changed from the panel and after the photos are cleared."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from telethon import TelegramClient
from telethon.tl.functions.users import GetFullUserRequest
from telethon.tl.types import InputUserSelf, User

from app.models import TgAccount

log = logging.getLogger(__name__)

MAX_AVATAR_BYTES = 60_000  # a small profile photo is 5-15 KB; anything bigger is not stored


@dataclass
class Card:
    last_name: str | None
    bio: str | None
    photo_count: int
    avatar: bytes | None


async def read_card(client: TelegramClient, me: User) -> Card:
    """Name from `me`, the bio from the full profile, the number of photos and the small current photo."""
    full = await client(GetFullUserRequest(InputUserSelf()))
    photos = await client.get_profile_photos("me", limit=1)
    avatar: bytes | None = None
    if photos:
        data = await client.download_profile_photo("me", file=bytes, download_big=False)
        if isinstance(data, bytes) and 0 < len(data) <= MAX_AVATAR_BYTES:
            avatar = data
    return Card(
        last_name=me.last_name or None,
        bio=full.full_user.about or None,
        photo_count=int(getattr(photos, "total", None) or len(photos)),
        avatar=avatar,
    )


def apply_card(account: TgAccount, card: Card) -> None:
    account.last_name, account.bio = card.last_name, card.bio
    account.photo_count, account.avatar = card.photo_count, card.avatar
    account.profile_read_at = datetime.now(UTC)


async def refresh_card(client: TelegramClient, account: TgAccount, me: User | None = None) -> bool:
    """Read and remember the profile. A failure here must not break what called it (the card just stays as it was):
    False then. The caller commits."""
    try:
        me = me or await client.get_me()
        if me is None:
            return False
        apply_card(account, await read_card(client, me))
        return True
    except Exception as exc:  # noqa: BLE001 - the profile card is a nicety, never a reason to fail a refresh
        log.info("Profile card of account %s not read: %s", account.id, exc)
        return False


def forget_photos(account: TgAccount) -> None:
    """After the photos were deleted."""
    account.photo_count, account.avatar = 0, None
    account.profile_read_at = datetime.now(UTC)
