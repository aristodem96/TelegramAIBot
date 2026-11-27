"""Sending one item of a global owner task with the account's connected client (ADR-036).

No plan limits, account limits or stop-words: only the text check for the account (length, Premium emoji replaced by
regular ones) and Telegram itself. Telegram's answers that protect the account (FloodWait, spam block, dead session)
are applied to the account as for any other send; the user's analytics and account log get nothing else."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon import errors as tg_errors
from telethon.tl import types as tl

from app.models import OwnerTask, OwnerTaskItem, Post, TgAccount
from app.models.enums import AccountEventType, AccountStatus, OwnerContentKind, OwnerItemStatus, OwnerTargetKind
from app.services.events import account_event
from app.services.owner_tasks import service
from app.services.owner_tasks.targets import (
    NotMember,
    TargetError,
    channel_peer,
    chat_peer,
    join_discussion,
    message_link,
    parse_target,
    private_peer,
    resolve_username,
)
from app.services.posting.formatting import entities_to_tl
from app.services.posting.validator import validate_post
from app.services.telegram import spam
from app.services.telegram.comments import find_comment_post
from app.services.telegram.errors import ErrorCategory, classify, wait_seconds
from app.services.telegram.joiner import classify_join_error
from app.services.telegram.media_sender import MediaMissing, MediaSender
from app.services.telegram.publisher import FLOOD_WAIT_MARGIN, PEER_FLOOD_PAUSE, SPAM_CODES
from app.services.telegram.sent_check import IN_FLIGHT, find_sent, refused

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
NETWORK_RETRY_SECONDS = 60
# Join errors that say nothing about the account: the item fails, the account goes on.
_JOIN_ERRORS = (
    tg_errors.InviteHashExpiredError,
    tg_errors.InviteHashInvalidError,
    tg_errors.ChannelPrivateError,
    tg_errors.UserBannedInChannelError,
    tg_errors.ChannelsTooMuchError,
    tg_errors.UsersTooMuchError,
)


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(slots=True)
class ItemOutcome:
    status: OwnerItemStatus
    code: str | None = None
    account_dead: bool = False
    spam_check: bool = False
    spam_flood: bool = False


def _content(item: OwnerTaskItem, task: OwnerTask, post: Post | None) -> tuple[str, list, list]:
    if task.content_kind == OwnerContentKind.POST:
        if post is None:
            raise TargetError("NO_POST", "The task's post was deleted")
        return post.text, list(post.entities or []), list(post.media or [])
    return item.text or "", list(item.entities or []), []


def _finish(item: OwnerTaskItem, status: OwnerItemStatus, code: str | None = None, text: str | None = None) -> None:
    item.status, item.error_code, item.error_text = status, code, text


async def _send(client: TelegramClient, db: AsyncSession, account: TgAccount, peer: object, text: str,
                entities: list, media: list, comment_to: int | None):  # fmt: skip
    tl_entities = entities_to_tl(entities)
    if media:
        return await MediaSender(db, client, account.id).send(peer, media, text, tl_entities, comment_to=comment_to)  # type: ignore[arg-type]
    return await client.send_message(
        peer,  # type: ignore[arg-type]
        text,
        formatting_entities=tl_entities,
        link_preview=True,
        comment_to=comment_to,
    )


async def _sent_before(client: TelegramClient, item: OwnerTaskItem, peer: object, text: str, media: list,
                       is_comment: bool) -> Any | None:  # fmt: skip
    """The message of an earlier attempt that was cut off after its request went to Telegram (ADR-067)."""
    if item.send_started_at is None:
        return None
    reply_to = item.reply_to_post_id if is_comment else None
    found = None
    if not is_comment or reply_to is not None:
        found = await find_sent(client, peer, item.send_started_at, text, bool(media), reply_to=reply_to)
    if found is None:
        item.send_started_at = None  # it never went out: this attempt sends it
    else:
        log.info("Owner task item %s: an interrupted attempt delivered it (message %s), not sent again", item.id,
                 found.id)  # fmt: skip
    return found


async def deliver(db: AsyncSession, item: OwnerTaskItem, task: OwnerTask, account: TgAccount,
                  client: TelegramClient, now: datetime | None = None) -> ItemOutcome:  # fmt: skip
    """Find the target with the account (join it when allowed), send, record the item. Commits."""
    now = now or _now()
    item.attempts += 1
    post = await db.get(Post, task.post_id) if task.post_id else None
    outcome = ItemOutcome(OwnerItemStatus.SENT)
    sending = False  # this attempt's request is on its way to Telegram
    try:
        text, entities, media = _content(item, task, post)
        check = validate_post(text, entities, media, is_premium=account.is_premium, premium_fallback=True)
        if not check.ok:
            first = check.errors[0]
            raise TargetError(first.code, first.message)
        target = parse_target(task.target_kind, task.target)
        comment_to: int | None = None
        if target.channel_id is not None:
            peer = await private_peer(db, account.id, target.channel_id, target.kind)
            if target.kind == OwnerTargetKind.COMMENTS:
                comment_to = target.post_id or await find_comment_post(client, peer, 1)
                if comment_to is None:
                    raise TargetError("NO_CHANNEL_POST", "The channel has no post with comments")
        elif target.kind == OwnerTargetKind.CHAT:
            assert target.link is not None
            peer, item.joined = await _joining(chat_peer(client, target.link, task.auto_join))
        elif target.kind == OwnerTargetKind.USER:
            assert target.username is not None
            peer = await resolve_username(client, target.username)
            if not isinstance(peer, tl.User):
                raise TargetError("NOT_A_USER", "The username belongs to a chat, not a person")
        else:
            assert target.username is not None
            peer, item.joined = await _joining(channel_peer(client, target.username, task.auto_join))
            comment_to = target.post_id or await find_comment_post(client, peer, 1)  # type: ignore[arg-type]
            if comment_to is None:
                raise TargetError("NO_CHANNEL_POST", "The channel has no post with comments")
        message = await _sent_before(client, item, peer, text, media, comment_to is not None)
        if message is None:
            # Saved before the request goes out: a worker stopped before the answer is recorded leaves it set, and the
            # next attempt looks in the chat instead of writing twice (ADR-067).
            item.send_started_at, item.reply_to_post_id = _now(), comment_to
            await db.commit()
            sending = True
            try:
                message = await _send(client, db, account, peer, text, check.entities, media, comment_to)
            except tg_errors.ChatGuestSendForbiddenError:
                if not task.auto_join or comment_to is None:
                    raise NotMember() from None
                item.joined = await _joining(join_discussion(client, peer)) or item.joined
                message = await _send(client, db, account, peer, text, check.entities, media, comment_to)
    except TargetError as exc:
        if sending:  # refused while joining the discussion: nothing went out
            item.send_started_at = None
        _finish(item, OwnerItemStatus.FAILED, exc.code, str(exc))
        outcome = ItemOutcome(OwnerItemStatus.FAILED, exc.code)
    except NotMember as exc:
        if sending:
            item.send_started_at = None
        _finish(item, OwnerItemStatus.SKIPPED, exc.code, "The account is not in the chat")
        outcome = ItemOutcome(OwnerItemStatus.SKIPPED, exc.code)
    except MediaMissing as exc:
        if sending:
            item.send_started_at = None
        _finish(item, OwnerItemStatus.FAILED, "MEDIA_MISSING", str(exc))
        outcome = ItemOutcome(OwnerItemStatus.FAILED, "MEDIA_MISSING")
    except Exception as exc:  # noqa: BLE001 - every Telegram / network error is classified and recorded
        if sending and refused(exc):
            item.send_started_at = None  # Telegram refused it: nothing went out (otherwise the retry looks first)
        outcome = _apply_error(db, item, account, exc, now)
        if item.send_started_at is not None and item.status == OwnerItemStatus.RETRY and item.scheduled_at:
            item.scheduled_at = max(item.scheduled_at, item.send_started_at + IN_FLIGHT)  # when the scheduler takes it
    else:
        item.tg_message_id = message.id
        item.message_link = message_link(peer, message.id, post_id=item.reply_to_post_id)
        item.sent_at = now if sending else (getattr(message, "date", None) or now)  # found: when Telegram got it
        item.send_started_at = None
        _finish(item, OwnerItemStatus.SENT)
        spam.note_success(account)
        if account.status == AccountStatus.PAUSED and account.paused_until and account.paused_until <= now:
            account.status, account.paused_until = AccountStatus.ACTIVE, None
    await service.close_run_if_finished(db, item.run_id, now)
    await db.commit()
    return outcome


async def _joining(awaitable):  # type: ignore[no-untyped-def]
    """Join errors about the chat (invite expired, banned, chat full) fail the item, not the account."""
    try:
        return await awaitable
    except _JOIN_ERRORS as exc:
        info = classify_join_error(exc)
        raise TargetError(info.code, info.message) from exc


def _apply_error(db: AsyncSession, item: OwnerTaskItem, account: TgAccount, exc: BaseException,
                 now: datetime) -> ItemOutcome:  # fmt: skip
    info = classify(exc)
    message = f"{info.message}. {info.hint}"
    deadline = None
    if info.category == ErrorCategory.ACCOUNT_PAUSE:
        seconds = wait_seconds(exc)
        pause = timedelta(seconds=seconds + FLOOD_WAIT_MARGIN) if seconds else PEER_FLOOD_PAUSE
        account.status, account.paused_until, account.last_error = AccountStatus.PAUSED, now + pause, info.code
        account_event(db, account.id, AccountEventType.FLOOD_WAIT, code=info.code, seconds=int(pause.total_seconds()))
        outcome = ItemOutcome(OwnerItemStatus.RETRY, info.code)
        outcome.spam_check = info.code in SPAM_CODES or spam.flood_needs_check(seconds)
        outcome.spam_flood = outcome.spam_check and info.code not in SPAM_CODES
        deadline = account.paused_until
    elif info.category == ErrorCategory.ACCOUNT_DEAD:
        account_event(db, account.id, AccountEventType.STATUS_CHANGED, old=account.status, new="dead")
        account.status, account.last_error = AccountStatus.DEAD, info.code
        _finish(item, OwnerItemStatus.FAILED, info.code, message)
        return ItemOutcome(OwnerItemStatus.FAILED, info.code, account_dead=True)
    elif info.category == ErrorCategory.RETRY and item.attempts < MAX_ATTEMPTS:
        deadline = now + timedelta(seconds=(wait_seconds(exc) or NETWORK_RETRY_SECONDS) + 1)
        outcome = ItemOutcome(OwnerItemStatus.RETRY, info.code)
    else:
        _finish(item, OwnerItemStatus.FAILED, info.code, message)
        return ItemOutcome(OwnerItemStatus.FAILED, info.code)
    _finish(item, OwnerItemStatus.RETRY, info.code, message)
    item.scheduled_at = deadline  # the run's 24-hour deadline skips it if the pause is longer
    return outcome


async def session_dead(db: AsyncSession, item_id: int, account_id: int, exc: BaseException) -> str:
    """The account's session was revoked (AUTH_KEY_DUPLICATED / UNREGISTERED…) before anything was sent."""
    db.expunge_all()
    now = _now()
    item = await db.get(OwnerTaskItem, item_id)
    account = await db.get(TgAccount, account_id)
    code = classify(exc).code
    if account is not None and account.status != AccountStatus.DEAD:
        account_event(db, account.id, AccountEventType.STATUS_CHANGED, old=account.status, new="dead")
        account.status, account.last_error = AccountStatus.DEAD, type(exc).__name__
    if item is not None:
        _finish(item, OwnerItemStatus.FAILED, code, "The account's session is no longer valid")
        await service.close_run_if_finished(db, item.run_id, now)
    await db.commit()
    return f"failed {code}"
