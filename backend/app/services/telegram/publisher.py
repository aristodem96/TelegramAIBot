"""Sending one Publication: validate -> preflight -> send -> record result and side effects.

Phase 1: text posts, one client per call. Phase 2 adds the client pool, media and the scheduler on top of this.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient, utils
from telethon.tl.types import InputPeerChannel, InputPeerChat, PeerChannel, PeerChat, TypeInputPeer

from app.models import AccountChat, Chat, Post, Publication, TgAccount
from app.models.enums import AccountEventType, AccountStatus, ChatType, PublicationStatus
from app.services.events import account_event
from app.services.posting.formatting import entities_to_tl
from app.services.posting.validator import RETRYABLE_CODES, ValidationResult, preflight, validate_post
from app.services.telegram.client import client_for_account
from app.services.telegram.errors import ErrorCategory, ErrorInfo, classify, wait_seconds

MAX_ATTEMPTS = 5
PEER_FLOOD_PAUSE = timedelta(hours=24)
FLOOD_WAIT_MARGIN = 5  # extra seconds on top of what Telegram asks
NETWORK_RETRY_DELAY = 60


@dataclass
class PublishOutcome:
    status: PublicationStatus
    code: str | None = None
    message: str | None = None
    retry_at: datetime | None = None


def _now() -> datetime:
    return datetime.now(UTC)


def input_peer(chat: Chat, link: AccountChat) -> TypeInputPeer:
    """Build the peer from stored ids: StringSession keeps no entity cache, so we never rely on it."""
    real_id, peer_type = utils.resolve_id(chat.tg_chat_id)
    if peer_type is PeerChat and chat.type == ChatType.GROUP:
        return InputPeerChat(chat_id=real_id)
    if peer_type is PeerChannel:
        if link.access_hash is None:
            raise LookupError("No access_hash for this group: re-sync the account groups")
        return InputPeerChannel(channel_id=real_id, access_hash=link.access_hash)
    raise LookupError(f"Unexpected peer id {chat.tg_chat_id} for a group")


class Publisher:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def _load(self, publication_id: int) -> tuple[Publication, TgAccount, Chat, Post, AccountChat | None]:
        pub = await self.db.get(Publication, publication_id)
        if pub is None:
            raise LookupError(f"Publication #{publication_id} not found")
        account = await self.db.get(TgAccount, pub.account_id)
        chat = await self.db.get(Chat, pub.chat_id)
        post = await self.db.get(Post, pub.post_id)
        assert account and chat and post
        link = await self.db.scalar(
            select(AccountChat).where(AccountChat.account_id == account.id, AccountChat.chat_id == chat.id)
        )
        return pub, account, chat, post, link

    # ---- result helpers ----

    async def _finish(self, pub: Publication, outcome: PublishOutcome) -> PublishOutcome:
        pub.status = outcome.status
        pub.error_code = outcome.code
        pub.error_text = outcome.message
        if outcome.retry_at:
            pub.scheduled_at = outcome.retry_at
        await self.db.commit()
        return outcome

    def _from_validation(self, result: ValidationResult) -> PublishOutcome:
        first = result.errors[0]
        message = "; ".join(i.message for i in result.errors)
        if first.code == "EXCLUDED":
            return PublishOutcome(PublicationStatus.SKIPPED, first.code, message)
        retry = [i for i in result.errors if i.code in RETRYABLE_CODES]
        if retry and len(retry) == len(result.errors):
            delay = max(int(i.params.get("retry_after", 60)) for i in retry)
            return PublishOutcome(PublicationStatus.RETRY, first.code, message, _now() + timedelta(seconds=delay))
        return PublishOutcome(PublicationStatus.FAILED, first.code, message)

    def _apply_error(
        self, exc: BaseException, info: ErrorInfo, pub: Publication, account: TgAccount, link: AccountChat
    ) -> PublishOutcome:
        now = _now()
        text = f"{info.message}. {info.hint}"
        if info.category in (ErrorCategory.CHAT_FORBIDDEN, ErrorCategory.CHAT_GONE, ErrorCategory.UNKNOWN):
            link.consecutive_errors += 1
            link.last_error_at = now
        if info.category == ErrorCategory.CHAT_GONE:
            link.is_member = False

        if info.category == ErrorCategory.ACCOUNT_PAUSE:
            seconds = wait_seconds(exc)
            pause = timedelta(seconds=seconds + FLOOD_WAIT_MARGIN) if seconds else PEER_FLOOD_PAUSE
            account.status = AccountStatus.PAUSED
            account.paused_until = now + pause
            account.last_error = info.code
            account_event(
                self.db, account.id, AccountEventType.FLOOD_WAIT, code=info.code, seconds=int(pause.total_seconds())
            )
            return PublishOutcome(PublicationStatus.RETRY, info.code, text, account.paused_until)

        if info.category == ErrorCategory.ACCOUNT_DEAD:
            account_event(self.db, account.id, AccountEventType.STATUS_CHANGED, old=account.status, new="dead")
            account.status = AccountStatus.DEAD
            account.last_error = info.code
            return PublishOutcome(PublicationStatus.FAILED, info.code, text)

        if info.category == ErrorCategory.RETRY and pub.attempts < MAX_ATTEMPTS:
            delay = (wait_seconds(exc) or NETWORK_RETRY_DELAY) + 1
            return PublishOutcome(PublicationStatus.RETRY, info.code, text, now + timedelta(seconds=delay))

        account_event(self.db, account.id, AccountEventType.ERROR, code=info.code, chat_id=link.chat_id)
        return PublishOutcome(PublicationStatus.FAILED, info.code, text)

    # ---- main ----

    async def publish(self, publication_id: int, client: TelegramClient | None = None) -> PublishOutcome:
        pub, account, chat, post, link = await self._load(publication_id)
        if pub.status == PublicationStatus.SENT:
            return PublishOutcome(PublicationStatus.SENT)
        pub.attempts += 1

        if post.is_blocked:
            return await self._finish(
                pub, PublishOutcome(PublicationStatus.SKIPPED, "POST_BLOCKED", "Blocked by moderation")
            )
        if link is None:
            return await self._finish(
                pub, PublishOutcome(PublicationStatus.FAILED, "NOT_MEMBER", "Account is not in the group")
            )
        if post.media:
            return await self._finish(
                pub, PublishOutcome(PublicationStatus.FAILED, "MEDIA_NOT_SUPPORTED", "Media posts arrive in phase 2")
            )

        content = validate_post(post.text, post.entities, post.media, is_premium=account.is_premium,
                                premium_fallback=post.premium_fallback)  # fmt: skip
        if not content.ok:
            return await self._finish(pub, self._from_validation(content))
        check = preflight(account, link, chat, post.text, content.entities, post.media)
        if not check.ok:
            return await self._finish(pub, self._from_validation(check))

        own_client = client is None
        client = client or client_for_account(account)
        try:
            if own_client:
                await client.connect()
            message = await client.send_message(
                input_peer(chat, link),
                post.text,
                formatting_entities=entities_to_tl(content.entities),
                link_preview=True,
            )
        except LookupError as exc:
            return await self._finish(pub, PublishOutcome(PublicationStatus.FAILED, "NO_ACCESS_HASH", str(exc)))
        except Exception as exc:  # noqa: BLE001 - every Telegram/network error is classified and recorded
            info = classify(exc)
            return await self._finish(pub, self._apply_error(exc, info, pub, account, link))
        finally:
            if own_client:
                await client.disconnect()

        now = _now()
        pub.tg_message_id = message.id
        pub.sent_at = now
        link.last_sent_at = now
        link.last_success_at = now
        link.consecutive_errors = 0
        if account.status == AccountStatus.PAUSED and (account.paused_until is None or account.paused_until <= now):
            account.status = AccountStatus.ACTIVE
            account.paused_until = None
        return await self._finish(pub, PublishOutcome(PublicationStatus.SENT))


async def create_and_publish(
    db: AsyncSession, user_id: int, account_id: int, chat_id: int, post_id: int
) -> tuple[Publication, PublishOutcome]:
    """Phase 1 helper (CLI): one-off immediate publication."""
    pub = Publication(
        user_id=user_id,
        account_id=account_id,
        chat_id=chat_id,
        post_id=post_id,
        scheduled_at=_now(),
        status=PublicationStatus.PENDING,
    )
    db.add(pub)
    await db.commit()
    outcome = await Publisher(db).publish(pub.id)
    return pub, outcome
