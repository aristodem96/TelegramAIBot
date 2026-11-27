"""Sending one Publication: validate -> preflight -> send -> record result and side effects.

Phase 1: text posts, one client per call. Phase 2 adds the client pool, media and the scheduler on top of this.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient, utils
from telethon import errors as tg_errors
from telethon.tl.types import InputPeerChannel, InputPeerChat, PeerChannel, PeerChat, TypeInputPeer

from app.core.config import get_settings
from app.models import AccountChat, Campaign, CampaignTarget, Chat, Post, Publication, TgAccount
from app.models.enums import AccountEventType, AccountStatus, ChatType, PublicationStatus
from app.services.billing.limits import send_gate
from app.services.events import account_event
from app.services.moderation.stopwords import STOP_WORD, find_in_content
from app.services.posting import limits
from app.services.posting.formatting import entities_to_tl
from app.services.posting.validator import RETRYABLE_CODES, ValidationResult, preflight, validate_post
from app.services.telegram import spam
from app.services.telegram.client import client_for_account
from app.services.telegram.comments import find_comment_post
from app.services.telegram.errors import ErrorCategory, ErrorInfo, classify, wait_seconds
from app.services.telegram.joiner import NoDiscussion, classify_join_error, enter_discussion
from app.services.telegram.leave import is_write_forbidden
from app.services.telegram.media_sender import MediaMissing, MediaSender
from app.services.telegram.sent_check import IN_FLIGHT, find_sent, refused

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
PEER_FLOOD_PAUSE = timedelta(hours=24)
FLOOD_WAIT_MARGIN = 5  # extra seconds on top of what Telegram asks
NETWORK_RETRY_DELAY = 60
SPAM_CODES = {"PEER_FLOOD", "ACCOUNT_RESTRICTED"}
# Refusals of the discussion group itself (the account's trouble with that group, not with the channel or Telegram):
# the comment fails for this account and another account of the campaign takes it.
DISCUSSION_REFUSALS = (
    tg_errors.ChannelPrivateError,
    tg_errors.UserBannedInChannelError,
    tg_errors.ChannelsTooMuchError,
    tg_errors.UserChannelsTooMuchError,
    tg_errors.ChannelInvalidError,
    tg_errors.UsersTooMuchError,
)


class DiscussionRefused(Exception):
    """The account could not join the channel's discussion group, so it cannot comment."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class PublishOutcome:
    status: PublicationStatus
    code: str | None = None
    message: str | None = None
    retry_at: datetime | None = None
    # Failure is tied to this account/chat pair: another account of the campaign may succeed.
    fallback: bool = False
    account_dead: bool = False
    account_frozen: bool = False  # Telegram froze the account (ADR-065): the worker marks it (once) and checks it
    spam_check: bool = False  # likely spam block: the worker asks @SpamBot about the account (ADR-019)
    leave_candidate: bool = False  # "write forbidden" N times in a row: the worker may leave the chat (ADR-021)
    # "auto": Telegram refused. "auto_rights": our own check of the synced rights refused (they may be out of date, so
    # the leave job reads the rights from Telegram again before leaving).
    leave_reason: str = "auto"
    spam_flood: bool = False  # the check is caused by a long FloodWait (possible "mute")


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
        if info.category == ErrorCategory.ACCOUNT_FROZEN:
            # The account's trouble, not the chat's and not a spam suspicion: another account takes the send; the
            # account itself is marked by the worker (one place, its row locked).
            return PublishOutcome(PublicationStatus.FAILED, info.code, text, fallback=True, account_frozen=True)
        if spam.note_error(account, exc):  # unexplained BadRequests in a row in different chats: likely spam block
            spam.hold_for_check(self.db, account, "publish", exc, now)
            message = "Likely spam block: the account is paused and checked in @SpamBot"
            return PublishOutcome(PublicationStatus.RETRY, spam.SUSPECTED, message, account.paused_until,
                                  spam_check=True)  # fmt: skip
        if info.category in (ErrorCategory.CHAT_FORBIDDEN, ErrorCategory.CHAT_GONE, ErrorCategory.UNKNOWN):
            link.consecutive_errors += 1
            link.last_error_at = now
        if info.category == ErrorCategory.CHAT_GONE:
            link.is_member = False
        leave_candidate = False
        if is_write_forbidden(exc):
            link.write_forbidden_errors = (link.write_forbidden_errors or 0) + 1
            leave_candidate = link.write_forbidden_errors >= get_settings().auto_leave_threshold

        if info.category == ErrorCategory.ACCOUNT_PAUSE:
            seconds = wait_seconds(exc)
            pause = timedelta(seconds=seconds + FLOOD_WAIT_MARGIN) if seconds else PEER_FLOOD_PAUSE
            account.status = AccountStatus.PAUSED
            account.paused_until = now + pause
            account.last_error = info.code
            account_event(
                self.db, account.id, AccountEventType.FLOOD_WAIT, code=info.code, seconds=int(pause.total_seconds())
            )
            outcome = PublishOutcome(PublicationStatus.RETRY, info.code, text, account.paused_until)
            if info.code in SPAM_CODES:  # PeerFlood / restricted: SpamBot tells the real end of the limit
                outcome.spam_check = True
            elif spam.flood_needs_check(seconds):  # long FloodWait may be a "mute" lifted by messaging SpamBot
                outcome.spam_check = outcome.spam_flood = True
            return outcome

        if info.category == ErrorCategory.ACCOUNT_DEAD:
            account_event(self.db, account.id, AccountEventType.STATUS_CHANGED, old=account.status, new="dead")
            account.status = AccountStatus.DEAD
            account.last_error = info.code
            return PublishOutcome(PublicationStatus.FAILED, info.code, text, fallback=True, account_dead=True)

        if info.category == ErrorCategory.RETRY and pub.attempts < MAX_ATTEMPTS:
            delay = (wait_seconds(exc) or NETWORK_RETRY_DELAY) + 1
            return PublishOutcome(PublicationStatus.RETRY, info.code, text, now + timedelta(seconds=delay))

        account_event(self.db, account.id, AccountEventType.ERROR, code=info.code, chat_id=link.chat_id)
        chat_level = info.category in (ErrorCategory.CHAT_FORBIDDEN, ErrorCategory.CHAT_GONE)
        return PublishOutcome(PublicationStatus.FAILED, info.code, text, fallback=chat_level,
                              leave_candidate=leave_candidate)  # fmt: skip

    def _count_rights_refusal(
        self, check: ValidationResult, has_media: bool, link: AccountChat, outcome: PublishOutcome
    ) -> None:
        """The rights of the last sync say the account cannot write text here: as good as a "write forbidden" answer
        of Telegram (the pair never gets to Telegram, so it would never be counted, and never left). Only for text
        posts (a refusal of media alone says nothing about text) and only for a chat the account is in and has not
        excluded."""
        codes = {e.code for e in check.errors}
        if (
            has_media
            or "TEXT_FORBIDDEN" not in codes
            or codes & {"NOT_MEMBER", "EXCLUDED", "ACCOUNT_DEAD", "ACCOUNT_DISCONNECTED"}
        ):
            return
        link.consecutive_errors += 1
        link.last_error_at = _now()
        link.write_forbidden_errors = (link.write_forbidden_errors or 0) + 1
        if link.write_forbidden_errors >= get_settings().auto_leave_threshold:
            outcome.leave_candidate, outcome.leave_reason = True, "auto_rights"

    # ---- campaign options ----

    async def _delete_previous(self, client: TelegramClient, peer: TypeInputPeer, pub: Publication) -> None:
        previous = await self.db.scalar(
            select(Publication)
            .where(
                Publication.campaign_id == pub.campaign_id,
                Publication.chat_id == pub.chat_id,
                Publication.account_id == pub.account_id,
                Publication.status == PublicationStatus.SENT,
                Publication.tg_message_id.is_not(None),
            )
            .order_by(Publication.sent_at.desc())
            .limit(1)
        )
        if previous is None:
            return
        try:
            await client.delete_messages(peer, [previous.tg_message_id])
        except Exception as exc:  # noqa: BLE001 - optional step must not block the new post
            log.info("Could not delete previous message %s: %s", previous.tg_message_id, exc)

    async def _pin(self, client: TelegramClient, peer: TypeInputPeer, message_id: int) -> None:
        try:
            await client.pin_message(peer, message_id, notify=False)
        except Exception as exc:  # noqa: BLE001 - pin is optional
            log.info("Could not pin message %s: %s", message_id, exc)

    # ---- channel comments ----

    async def _comment_offset(self, campaign: Campaign | None, chat_id: int, pub: Publication) -> int:
        if pub.comment_offset:  # one post of a range: its own position
            return pub.comment_offset
        if campaign is None:
            return 1
        target = await self.db.scalar(
            select(CampaignTarget).where(CampaignTarget.campaign_id == campaign.id, CampaignTarget.chat_id == chat_id)
        )
        if target is not None and target.comment_post_offset:
            return target.comment_post_offset
        return campaign.comment_post_offset or 1

    # ---- an interrupted send (ADR-067) ----

    async def _mark_sending(self, pub: Publication, reply_to: int | None) -> None:
        """Saved before the request goes out: if the worker stops before the answer is recorded, the next attempt looks
        for the post in the chat instead of sending it again. The attempt counts from here."""
        pub.send_started_at = _now()
        pub.reply_to_post_id = reply_to
        await self.db.commit()

    async def _sent_before(
        self, client: TelegramClient, peer: TypeInputPeer, pub: Publication, post: Post, is_comment: bool
    ) -> Any | None:
        """The message of an earlier attempt that was cut off after its request went to Telegram, if it is there."""
        if pub.send_started_at is None:
            return None
        reply_to = pub.reply_to_post_id if is_comment else None
        found = None
        if not is_comment or reply_to is not None:
            found = await find_sent(client, peer, pub.send_started_at, post.text, bool(post.media), reply_to=reply_to)
        if found is None:
            pub.send_started_at = None  # it never went out: this attempt sends it
        else:
            log.info("Publication %s: an interrupted attempt delivered it (message %s), not sent again", pub.id,
                     found.id)  # fmt: skip
        return found

    async def _already_commented(self, pub: Publication, post_id: int) -> bool:
        existing = await self.db.scalar(
            select(Publication.id).where(
                Publication.account_id == pub.account_id,
                Publication.chat_id == pub.chat_id,
                Publication.reply_to_post_id == post_id,
                Publication.status == PublicationStatus.SENT,
                Publication.id != pub.id,
            )
        )
        return existing is not None

    async def _join_discussion(self, client: TelegramClient, peer: TypeInputPeer, link: AccountChat) -> None:
        """The channel lets only members of its discussion group comment: the account joins it now. A refusal of the
        group raises DiscussionRefused; FloodWait, a dead / frozen session and the network go to the usual handling."""
        try:
            joined = await enter_discussion(client, peer)
        except NoDiscussion as exc:
            raise DiscussionRefused("COMMENTS_DISABLED", "The channel has no comments") from exc
        except tg_errors.InviteRequestSentError as exc:
            message = "The discussion group admits by request: a request was sent, comments wait for the admins"
            raise DiscussionRefused("JOIN_REQUIRED", message) from exc
        except DISCUSSION_REFUSALS as exc:
            info = classify_join_error(exc)
            raise DiscussionRefused("JOIN_REQUIRED", f"Could not join the discussion group: {info.message}") from exc
        if joined:
            log.info("Account %s joined the discussion group of chat %s to comment", link.account_id, link.chat_id)
        link.rights = {**(link.rights or {}), "join_required": False}

    # ---- main ----

    async def publish(self, publication_id: int, client: TelegramClient | None = None) -> PublishOutcome:
        pub, account, chat, post, link = await self._load(publication_id)
        if pub.status == PublicationStatus.SENT:
            return PublishOutcome(PublicationStatus.SENT)
        if pub.status == PublicationStatus.SKIPPED:
            # Stopped / paused / deleted campaign (or the owner's choice) while the job waited for the account's pause:
            # the row was re-read after the wait, so a skip made meanwhile must win. Never send a skipped publication.
            return PublishOutcome(PublicationStatus.SKIPPED, pub.error_code)
        pub.attempts += 1

        if post.is_blocked:
            return await self._finish(
                pub, PublishOutcome(PublicationStatus.SKIPPED, "POST_BLOCKED", "Blocked by moderation")
            )
        hit = await find_in_content(self.db, post.text, post.entities)
        if hit is not None:  # added to the stop list after the post was saved (ADR-027)
            message = f"The post contains a forbidden {hit.kind.value}: {hit.pattern}"
            return await self._finish(pub, PublishOutcome(PublicationStatus.SKIPPED, STOP_WORD, message))
        if link is None:
            return await self._finish(
                pub,
                PublishOutcome(PublicationStatus.FAILED, "NOT_MEMBER", "Account is not in the group", fallback=True),
            )
        campaign = await self.db.get(Campaign, pub.campaign_id) if pub.campaign_id else None
        if campaign is not None and campaign.ends_at is not None and campaign.ends_at <= _now():
            # The campaign's end time came while this send waited (its queue or the account's pause): not sent.
            return await self._finish(
                pub, PublishOutcome(PublicationStatus.SKIPPED, "CAMPAIGN_ENDED", "The campaign end time has passed")
            )
        is_comment = chat.type == ChatType.CHANNEL

        content = validate_post(post.text, post.entities, post.media, is_premium=account.is_premium,
                                premium_fallback=post.premium_fallback)  # fmt: skip
        if not content.ok:
            return await self._finish(pub, self._from_validation(content))
        check = preflight(account, link, chat, post.text, content.entities, post.media)
        if not check.ok:
            outcome = self._from_validation(check)
            outcome.fallback = outcome.status == PublicationStatus.FAILED and outcome.code in PREFLIGHT_FALLBACK_CODES
            self._count_rights_refusal(check, bool(post.media), link, outcome)
            return await self._finish(pub, outcome)
        # Comments need the discussion group and the account is not in it (last sync): it joins before the comment.
        join_first = is_comment and any(w.code == "JOIN_REQUIRED" for w in check.warnings)
        gate = await send_gate(self.db, pub.user_id, _now())  # plan: subscription over / sends per day (ADR-026)
        if gate is not None and gate.retry_at is None:
            return await self._finish(
                pub, PublishOutcome(PublicationStatus.SKIPPED, gate.code, "The subscription has ended")
            )
        if gate is not None:
            message = "The plan's daily limit of sends is reached; the publication waits"
            return await self._finish(pub, PublishOutcome(PublicationStatus.RETRY, gate.code, message, gate.retry_at))
        retry_at = await limits.retry_time(self.db, account, limits.kind_of(chat), _now())
        if retry_at is not None:  # hourly / daily limit of the account: send when the window frees up
            message = "Account sending limit reached; the publication waits"
            return await self._finish(pub, PublishOutcome(PublicationStatus.RETRY, "ACCOUNT_LIMIT", message, retry_at))

        own_client = client is None
        client = client or client_for_account(account)
        sending = False  # this attempt's request is on its way to Telegram
        try:
            if own_client:
                await client.connect()
            peer = input_peer(chat, link)
            message = await self._sent_before(client, peer, pub, post, is_comment)
            if message is None:
                reply_to: int | None = None
                if is_comment:
                    reply_to = await find_comment_post(client, peer, await self._comment_offset(campaign, chat.id, pub))
                    if reply_to is None:
                        return await self._finish(
                            pub,
                            PublishOutcome(
                                PublicationStatus.FAILED, "NO_CHANNEL_POST", "No post with comments at the position"
                            ),
                        )
                    if (campaign is None or campaign.skip_already_commented) and await self._already_commented(
                        pub, reply_to
                    ):
                        return await self._finish(
                            pub,
                            PublishOutcome(
                                PublicationStatus.SKIPPED, "ALREADY_COMMENTED", "Account already commented this post"
                            ),
                        )
                elif campaign and campaign.delete_previous:
                    await self._delete_previous(client, peer, pub)
                silent = bool(campaign and campaign.silent)
                tl_entities = entities_to_tl(content.entities)
                if join_first:
                    await self._join_discussion(client, peer, link)

                async def send() -> Any:
                    if post.media:
                        sender = MediaSender(self.db, client, account.id)
                        return await sender.send(
                            peer, post.media, post.text, tl_entities, silent=silent, comment_to=reply_to
                        )
                    return await client.send_message(
                        peer,
                        post.text,
                        formatting_entities=tl_entities,
                        link_preview=True,
                        silent=silent,
                        comment_to=reply_to,
                    )

                await self._mark_sending(pub, reply_to)
                sending = True
                try:
                    message = await send()
                except tg_errors.ChatGuestSendForbiddenError:
                    if not is_comment or join_first:
                        raise
                    # The group started to admit only members after the last sync: join it and send once more.
                    await self._join_discussion(client, peer, link)
                    message = await send()
            if not is_comment and campaign and campaign.pin and (link.rights or {}).get("pin_messages"):
                await self._pin(client, peer, message.id)
        except LookupError as exc:
            return await self._finish(pub, PublishOutcome(PublicationStatus.FAILED, "NO_ACCESS_HASH", str(exc)))
        except DiscussionRefused as exc:
            pub.send_started_at = None  # refused before the comment went out
            return await self._finish(
                pub, PublishOutcome(PublicationStatus.FAILED, exc.code, str(exc), fallback=exc.code == "JOIN_REQUIRED")
            )
        except MediaMissing as exc:
            pub.send_started_at = None  # found missing before anything was asked of Telegram
            return await self._finish(pub, PublishOutcome(PublicationStatus.FAILED, "MEDIA_MISSING", str(exc)))
        except Exception as exc:  # noqa: BLE001 - every Telegram/network error is classified and recorded
            if sending and refused(exc):
                pub.send_started_at = None  # Telegram refused it: nothing went out
            # Otherwise (the network or Telegram's server failed mid-request) the mark stays: the retry looks first,
            # and the scheduler takes it up only when the mark is no longer fresh.
            info = classify(exc)
            outcome = self._apply_error(exc, info, pub, account, link)
            if pub.send_started_at is not None and outcome.retry_at is not None:
                outcome.retry_at = max(outcome.retry_at, pub.send_started_at + IN_FLIGHT)
            return await self._finish(pub, outcome)
        finally:
            if own_client:
                await client.disconnect()

        now = _now()
        sent_at = now if sending else (getattr(message, "date", None) or now)  # found: when Telegram got it
        pub.tg_message_id = message.id
        pub.sent_at = sent_at
        pub.send_started_at = None
        link.last_sent_at = sent_at
        link.last_success_at = sent_at
        link.consecutive_errors = 0
        link.write_forbidden_errors = 0
        spam.note_success(account)
        if account.status == AccountStatus.PAUSED and (account.paused_until is None or account.paused_until <= now):
            account.status = AccountStatus.ACTIVE
            account.paused_until = None
        return await self._finish(pub, PublishOutcome(PublicationStatus.SENT))


PREFLIGHT_FALLBACK_CODES = {
    "NOT_MEMBER",
    "TEXT_FORBIDDEN",
    "MEDIA_FORBIDDEN",
    "LINKS_FORBIDDEN",
    "ACCOUNT_DEAD",
}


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
