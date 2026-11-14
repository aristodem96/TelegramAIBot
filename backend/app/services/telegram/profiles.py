"""Bulk profile editing of accounts: a draft batch (from templates with variables and/or AI), preview and edit,
paced application by the worker with a snapshot of the old values, and rollback (docs/modules/accounts.md)."""

import logging
import re
import string
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon import errors as tg_errors
from telethon.tl.functions.account import UpdateProfileRequest, UpdateUsernameRequest
from telethon.tl.functions.photos import DeletePhotosRequest, GetUserPhotosRequest, UploadProfilePhotoRequest
from telethon.tl.functions.users import GetFullUserRequest
from telethon.tl.types import InputPhoto, InputUserSelf

from app.core import tg_limits
from app.core.config import get_settings
from app.models import MediaFile, ProfileBatch, ProfileItem, TgAccount
from app.models.enums import (
    AccountEventType,
    AccountStatus,
    ProfileBatchStatus,
    ProfileItemStatus,
)
from app.services.errors import ServiceError
from app.services.events import account_event
from app.services.media.storage import path_for
from app.services.telegram import account_card
from app.services.telegram.accounts import DEAD_SESSION_ERRORS

log = logging.getLogger(__name__)

FIELDS = ("first_name", "last_name", "bio", "username")
_USERNAME = re.compile(rf"^[A-Za-z][A-Za-z0-9_]{{{tg_limits.USERNAME_MIN - 1},{tg_limits.USERNAME_MAX - 1}}}$")
FLOOD_MARGIN = 10
# Username problems do not undo the other changes: the item is done with a warning code.
_USERNAME_ERRORS = {
    "UsernameOccupiedError": "USERNAME_OCCUPIED",
    "UsernameInvalidError": "USERNAME_INVALID",
    "UsernamePurchaseAvailableError": "USERNAME_OCCUPIED",
}


class ProfileError(ServiceError):
    """Profile batch errors; `code` is what the panel translates (default: a generic 400-like invalid input)."""

    code = "PROFILE_ERROR"


def _now() -> datetime:
    return datetime.now(UTC)


# ---- building a draft ----


class _Vars(dict):  # type: ignore[type-arg]
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"  # unknown variables stay visible in the preview


def render(template: str, variables: dict[str, Any]) -> str:
    """ "Support {brand} #{n}" -> "Support Acme #3". Unknown variables are left as they are."""
    return string.Formatter().vformat(template, (), _Vars(variables)).strip()


def problem_list(item: ProfileItem, account: TgAccount) -> list[tuple[str, str, int | None]]:
    """Why the item cannot be applied as is: (field, code, limit). Codes: EMPTY, TOO_LONG (limit), BAD_FORMAT,
    VARIABLE (an unfilled {variable}) and, for the pseudo-field "account", NOT_ACTIVE (the session is not connected).
    The panel translates them next to the cell."""
    found: list[tuple[str, str, int | None]] = []
    if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        found.append(("account", "NOT_ACTIVE", None))
    if item.first_name is not None and not item.first_name.strip():
        found.append(("first_name", "EMPTY", None))
    for name, limit in (("first_name", tg_limits.FIRST_NAME_MAX), ("last_name", tg_limits.LAST_NAME_MAX),
                        ("bio", tg_limits.bio_limit(account.is_premium))):  # fmt: skip
        value = getattr(item, name)
        if value and len(value) > limit:
            found.append((name, "TOO_LONG", limit))
    if item.username and not _USERNAME.match(item.username):
        found.append(("username", "BAD_FORMAT", None))
    for name in FIELDS:
        value = getattr(item, name)
        if value and re.search(r"\{\w+\}", value):
            found.append((name, "VARIABLE", None))
    return found


def problems(item: ProfileItem, account: TgAccount) -> list[str]:
    """The same as `problem_list`, as English sentences (CLI, error text)."""
    texts = {
        "EMPTY": lambda f, n: "first name cannot be empty",
        "TOO_LONG": lambda f, n: f"{f} is longer than {n}",
        "BAD_FORMAT": lambda f, n: "username: 5-32 letters, digits or _, starting with a letter",
        "VARIABLE": lambda f, n: f"{f} has an unfilled variable",
        "NOT_ACTIVE": lambda f, n: "the account is not connected",
    }
    return [texts[code](field, limit) for field, code, limit in problem_list(item, account)]


async def create_batch(
    db: AsyncSession,
    user_id: int,
    account_ids: list[int],
    *,
    templates: dict[str, str] | None = None,
    variables: dict[str, Any] | None = None,
    note: str | None = None,
) -> ProfileBatch:
    """A draft for the accounts; field templates may use {n} (1-based number), {first_name}, {username} (current
    values) and any user variables like {brand}, {city}. Caller commits."""
    ids = list(dict.fromkeys(account_ids))
    accounts = {a.id: a for a in await db.scalars(select(TgAccount).where(TgAccount.id.in_(ids)))}
    if len(accounts) != len(ids) or any(a.user_id != user_id for a in accounts.values()):
        raise ProfileError("Some accounts do not exist or belong to another user", code="NOT_FOUND", kind="not_found")
    unknown = set(templates or {}) - set(FIELDS)
    if unknown:
        raise ProfileError(f"Unknown fields: {', '.join(sorted(unknown))}", code="PROFILE_UNKNOWN_FIELD")
    batch = ProfileBatch(user_id=user_id, note=note)
    db.add(batch)
    await db.flush()
    for n, account_id in enumerate(ids, start=1):
        account = accounts[account_id]
        values = (variables or {}) | {
            "n": n,
            "first_name": account.first_name or "",
            "username": account.username or "",
        }
        item = ProfileItem(batch_id=batch.id, account_id=account_id)
        for field, template in (templates or {}).items():
            setattr(item, field, render(template, values))
        db.add(item)
    await db.flush()
    await db.refresh(batch, ["items"])
    return batch


async def get_batch(db: AsyncSession, user_id: int, batch_id: int) -> ProfileBatch:
    batch = await db.get(ProfileBatch, batch_id)
    if batch is None or batch.user_id != user_id:
        raise ProfileError(f"Batch #{batch_id} not found", code="NOT_FOUND", kind="not_found")
    return batch


def _draft(batch: ProfileBatch) -> None:
    if batch.status != ProfileBatchStatus.DRAFT:
        raise ProfileError("Only a draft can be changed", code="PROFILE_NOT_DRAFT", kind="conflict")


async def delete_draft(db: AsyncSession, batch: ProfileBatch) -> None:
    """Throw away a draft that was not applied (applied batches stay in the history). Caller commits."""
    _draft(batch)
    await db.delete(batch)


async def set_value(db: AsyncSession, batch: ProfileBatch, item_id: int, field: str, value: str | None) -> None:
    """Edit one cell of the preview. None = keep the account's current value. Caller commits."""
    _draft(batch)
    if field not in FIELDS:
        raise ProfileError(f"Unknown field {field!r}", code="PROFILE_UNKNOWN_FIELD")
    item = next((i for i in batch.items if i.id == item_id), None)
    if item is None:
        raise ProfileError(f"Item #{item_id} is not in the batch", code="NOT_FOUND", kind="not_found")
    setattr(item, field, value)


async def set_avatar(db: AsyncSession, batch: ProfileBatch, item_id: int, media_id: int | None) -> None:
    """The photo of one account in the preview (None = do not change the photo). Caller commits."""
    _draft(batch)
    item = next((i for i in batch.items if i.id == item_id), None)
    if item is None:
        raise ProfileError(f"Item #{item_id} is not in the batch", code="NOT_FOUND", kind="not_found")
    if media_id is not None:
        media = await db.get(MediaFile, media_id)
        if media is None or media.user_id != batch.user_id or media.kind != "photo":
            raise ProfileError("Avatars must be the user's uploaded photos", code="PROFILE_BAD_AVATARS")
    item.avatar_media_id = media_id


async def assign_avatars(db: AsyncSession, batch: ProfileBatch, media_ids: list[int]) -> None:
    """Distribute the user's uploaded photos over the accounts (round robin). Caller commits."""
    _draft(batch)
    media = {m.id: m for m in await db.scalars(select(MediaFile).where(MediaFile.id.in_(media_ids)))}
    photos = [media[i] for i in media_ids if i in media and media[i].user_id == batch.user_id]
    if not photos or any(p.kind != "photo" for p in photos):
        raise ProfileError("Avatars must be the user's uploaded photos", code="PROFILE_BAD_AVATARS")
    for n, item in enumerate(batch.items):
        item.avatar_media_id = photos[n % len(photos)].id


# ---- applying ----


def _has_changes(item: ProfileItem) -> bool:
    return any(getattr(item, f) is not None for f in FIELDS) or item.avatar_media_id or item.remove_photo_id


async def start_batch(db: AsyncSession, batch: ProfileBatch, now: datetime | None = None) -> None:
    """Validate and queue the batch; accounts are changed one after another with a pause. Caller commits."""
    _draft(batch)
    now = now or _now()
    accounts = {
        a.id: a
        for a in await db.scalars(select(TgAccount).where(TgAccount.id.in_([i.account_id for i in batch.items])))
    }
    errors = [f"account #{i.account_id}: {p}" for i in batch.items for p in problems(i, accounts[i.account_id])]
    if errors:
        raise ProfileError("; ".join(errors), code="PROFILE_HAS_PROBLEMS", params={"count": len(errors)})
    interval = timedelta(seconds=get_settings().profile_change_interval)
    order = 0
    for item in batch.items:
        if not _has_changes(item):
            item.status = ProfileItemStatus.SKIPPED
            continue
        item.status, item.scheduled_at = ProfileItemStatus.PENDING, now + order * interval
        order += 1
    batch.status = ProfileBatchStatus.APPLYING if order else ProfileBatchStatus.DONE


async def due_items(db: AsyncSession, now: datetime, limit: int = 100) -> list[ProfileItem]:
    return list(
        await db.scalars(
            select(ProfileItem)
            .where(ProfileItem.status == ProfileItemStatus.PENDING, ProfileItem.scheduled_at <= now)
            .order_by(ProfileItem.scheduled_at)
            .limit(limit)
        )
    )


async def _current(client: TelegramClient) -> tuple[Any, str]:
    me = await client.get_me()
    full = await client(GetFullUserRequest(InputUserSelf()))
    return me, full.full_user.about or ""


async def _remove_photo(client: TelegramClient, photo_id: int) -> None:
    photos = await client(GetUserPhotosRequest(InputUserSelf(), offset=0, max_id=0, limit=50))
    photo = next((p for p in photos.photos if p.id == photo_id), None)
    if photo is not None:
        await client(DeletePhotosRequest([InputPhoto(photo.id, photo.access_hash, photo.file_reference)]))


async def apply_item(db: AsyncSession, item_id: int, client: TelegramClient) -> str:
    """Apply one account's changes: snapshot the old values, update name / bio, username, avatar. Commits."""
    item = await db.get(ProfileItem, item_id)
    if item is None or item.status != ProfileItemStatus.PENDING:
        return "noop"
    account = await db.get(TgAccount, item.account_id)
    batch = await db.get(ProfileBatch, item.batch_id)
    assert account is not None and batch is not None
    item.attempts += 1
    changed: list[str] = []
    try:
        me, about = await _current(client)
        if item.attempts == 1 or item.old_first_name is None:  # keep the very first snapshot on retries
            item.old_first_name, item.old_last_name = me.first_name or "", me.last_name or ""
            item.old_bio, item.old_username = about, me.username or ""
        profile = {"first_name": item.first_name, "last_name": item.last_name, "about": item.bio}
        if any(v is not None for v in profile.values()):
            await client(UpdateProfileRequest(**profile))
            changed += [
                f for f, v in zip(("first_name", "last_name", "bio"), profile.values(), strict=True) if v is not None
            ]
        if item.username is not None and item.username != (me.username or ""):
            try:
                await client(UpdateUsernameRequest(item.username))
                changed.append("username")
            except tg_errors.RPCError as exc:
                code = _USERNAME_ERRORS.get(type(exc).__name__)
                if code is None:
                    raise
                item.error_code, item.error_text = code, str(exc)[:500]
        if item.avatar_media_id:
            media = await db.get(MediaFile, item.avatar_media_id)
            if media is not None:
                uploaded = await client.upload_file(str(path_for(media)))
                result = await client(UploadProfilePhotoRequest(file=uploaded))
                item.new_photo_id = result.photo.id
                changed.append("avatar")
        if item.remove_photo_id:
            await _remove_photo(client, item.remove_photo_id)
            changed.append("avatar")
    except tg_errors.FloodWaitError as exc:
        item.scheduled_at = _now() + timedelta(seconds=exc.seconds + FLOOD_MARGIN)
        account_event(db, account.id, AccountEventType.FLOOD_WAIT, seconds=exc.seconds, during="profile")
        await db.commit()
        return f"deferred {exc.seconds} s"
    except DEAD_SESSION_ERRORS as exc:
        account.status, account.last_error = AccountStatus.DEAD, type(exc).__name__
        return await _finish(db, batch, item, ProfileItemStatus.FAILED, "ACCOUNT_DEAD", str(exc))
    except tg_errors.RPCError as exc:
        return await _finish(db, batch, item, ProfileItemStatus.FAILED, type(exc).__name__, str(exc))

    if "first_name" in changed:
        account.first_name = item.first_name
    if "username" in changed:
        account.username = item.username or None
    if changed:  # the card shows what Telegram really has now (name, bio, photo)
        await account_card.refresh_card(client, account)
    account_event(db, account.id, AccountEventType.PROFILE_CHANGED, batch=batch.id, fields=changed)
    return await _finish(db, batch, item, ProfileItemStatus.DONE, item.error_code, item.error_text)


async def _finish(
    db: AsyncSession,
    batch: ProfileBatch,
    item: ProfileItem,
    status: ProfileItemStatus,
    code: str | None,
    text: str | None,
) -> str:
    item.status, item.applied_at = status, _now()
    item.error_code, item.error_text = code, (text or "")[:500] or None
    await db.flush()
    if not any(i.status == ProfileItemStatus.PENDING for i in batch.items):
        batch.status = ProfileBatchStatus.DONE
    await db.commit()
    return f"{status.value} {code or ''}".strip()


async def cancel_batch(db: AsyncSession, batch: ProfileBatch) -> None:
    """Stop an applying batch: the accounts not yet changed are skipped, the changed ones stay (and can be rolled
    back). Caller commits."""
    if batch.status != ProfileBatchStatus.APPLYING:
        raise ProfileError("Only an applying batch can be cancelled", code="PROFILE_NOT_APPLYING", kind="conflict")
    for item in batch.items:
        if item.status == ProfileItemStatus.PENDING:
            item.status = ProfileItemStatus.SKIPPED
    done = any(i.status == ProfileItemStatus.DONE for i in batch.items)
    batch.status = ProfileBatchStatus.DONE if done else ProfileBatchStatus.CANCELLED


# ---- rollback ----


async def rollback_batch(db: AsyncSession, batch: ProfileBatch, now: datetime | None = None) -> ProfileBatch:
    """A new batch that brings back the old values of every applied account and removes avatars it uploaded.
    Started at once. Caller commits."""
    if batch.status not in (ProfileBatchStatus.DONE, ProfileBatchStatus.APPLYING):
        raise ProfileError("Only an applied batch can be rolled back", code="PROFILE_NOT_ROLLBACKABLE", kind="conflict")
    revert = ProfileBatch(user_id=batch.user_id, reverts_batch_id=batch.id, note=f"rollback of #{batch.id}")
    db.add(revert)
    await db.flush()
    for item in batch.items:
        if item.status != ProfileItemStatus.DONE:
            continue
        back = ProfileItem(batch_id=revert.id, account_id=item.account_id, remove_photo_id=item.new_photo_id)
        for field in FIELDS:  # only the fields this batch changed
            if getattr(item, field) is not None:
                setattr(back, field, getattr(item, f"old_{field}") or ("" if field != "first_name" else None))
        db.add(back)
    await db.flush()
    await db.refresh(revert, ["items"])
    await start_batch(db, revert, now)
    return revert
