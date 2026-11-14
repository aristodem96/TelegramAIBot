"""Profile photos and privacy of an account: delete all photos, hide the phone number, forbid calls.

Hiding the number means "nobody" may see it AND the account is found by number only by contacts (the second setting is
what keeps strangers who have the number from finding the account). Forbidding calls means "nobody" may call."""

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon.tl.functions.account import GetPrivacyRequest, SetPrivacyRequest
from telethon.tl.functions.photos import DeletePhotosRequest, GetUserPhotosRequest
from telethon.tl.types import (
    InputPhoto,
    InputPrivacyKeyAddedByPhone,
    InputPrivacyKeyPhoneCall,
    InputPrivacyKeyPhoneNumber,
    InputPrivacyValueAllowAll,
    InputPrivacyValueAllowContacts,
    InputPrivacyValueDisallowAll,
    InputUserSelf,
    PrivacyValueAllowAll,
    PrivacyValueAllowContacts,
    PrivacyValueAllowUsers,
)

from app.models import TgAccount
from app.models.enums import AccountEventType
from app.services.events import account_event

PAGE = 100
MAX_ROUNDS = 20  # photos deleted page by page; a profile never has this many


async def clear_photos(client: TelegramClient) -> int:
    """Deletes every profile photo of the account and returns how many there were."""
    deleted = 0
    for _ in range(MAX_ROUNDS):
        page = await client(GetUserPhotosRequest(InputUserSelf(), offset=0, max_id=0, limit=PAGE))
        photos = [p for p in page.photos if hasattr(p, "file_reference")]
        if not photos:
            break
        await client(DeletePhotosRequest([InputPhoto(p.id, p.access_hash, p.file_reference) for p in photos]))
        deleted += len(photos)
    return deleted


def _nobody(rules: list) -> bool:
    """ "Nobody": the rules do not let anyone in (a user allowed by name is someone, so it is not "nobody")."""
    allows = (PrivacyValueAllowAll, PrivacyValueAllowContacts, PrivacyValueAllowUsers)
    return not any(isinstance(r, allows) for r in rules)


async def read_privacy(client: TelegramClient) -> tuple[bool, bool]:
    """(phone number hidden, calls forbidden) as Telegram has them now."""
    phone = await client(GetPrivacyRequest(InputPrivacyKeyPhoneNumber()))
    calls = await client(GetPrivacyRequest(InputPrivacyKeyPhoneCall()))
    return _nobody(phone.rules), _nobody(calls.rules)


async def apply_privacy(client: TelegramClient, *, hide_phone: bool | None, block_calls: bool | None) -> None:
    """Sets only what is asked (None = leave as it is). Telegram's defaults come back with `False`: the number is shown
    to contacts and the account can be found by it, calls are allowed to everyone."""
    if hide_phone is not None:
        await client(
            SetPrivacyRequest(
                InputPrivacyKeyPhoneNumber(),
                [InputPrivacyValueDisallowAll() if hide_phone else InputPrivacyValueAllowContacts()],
            )
        )
        await client(
            SetPrivacyRequest(
                InputPrivacyKeyAddedByPhone(),
                [InputPrivacyValueAllowContacts() if hide_phone else InputPrivacyValueAllowAll()],
            )
        )
    if block_calls is not None:
        await client(
            SetPrivacyRequest(
                InputPrivacyKeyPhoneCall(),
                [InputPrivacyValueDisallowAll() if block_calls else InputPrivacyValueAllowAll()],
            )
        )


async def run(
    db: AsyncSession,
    client: TelegramClient,
    account: TgAccount,
    *,
    hide_phone: bool | None,
    block_calls: bool | None,
) -> tuple[bool, bool]:
    """Apply, read back what Telegram really has and remember it on the account. Commits."""
    await apply_privacy(client, hide_phone=hide_phone, block_calls=block_calls)
    hidden, blocked = await read_privacy(client)
    changed = (account.phone_hidden, account.calls_blocked) != (hidden, blocked)
    account.phone_hidden, account.calls_blocked = hidden, blocked
    account.privacy_checked_at = datetime.now(UTC)
    if changed and (hide_phone is not None or block_calls is not None):
        account_event(db, account.id, AccountEventType.PRIVACY_CHANGED, phone_hidden=hidden, calls_blocked=blocked)
    await db.commit()
    return hidden, blocked
