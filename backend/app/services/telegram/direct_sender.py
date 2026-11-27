"""Sending the campaign's post to one person in a private message (ADR-044).

The way it is checked mirrors a group send (`publisher.py`): the post, the stop list, the plan, the account's limits,
then the account finds the person (a username is looked up, a phone is added to the contacts for a moment), writes and
the result is recorded. What differs is what a failure means: a person who cannot be written to (not found, privacy,
blocked us) is final for THAT person; a problem of the account (FloodWait, PeerFlood, a dead session) sends the person
back to the pool so that another account writes, and the account is paused / checked in @SpamBot (the owner's choice:
an account that Telegram limited stops writing at once)."""

import logging
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon import errors as tg_errors
from telethon.tl.functions.contacts import DeleteContactsRequest, ImportContactsRequest
from telethon.tl.types import InputPeerUser, InputPhoneContact, InputUser

from app.models import Campaign, CampaignRecipient, Post, TgAccount
from app.models.enums import AccountEventType, AccountStatus, CampaignStatus, LimitKind, RecipientStatus
from app.services.billing import limits as plan_limits
from app.services.billing import usage as plan_usage
from app.services.billing.limits import send_gate
from app.services.billing.subscription import get_entitlement
from app.services.events import account_event
from app.services.moderation.stopwords import STOP_WORD, find_in_content
from app.services.posting import direct
from app.services.posting.formatting import entities_to_tl
from app.services.posting.validator import validate_post
from app.services.telegram import spam
from app.services.telegram.client import client_for_account
from app.services.telegram.errors import ErrorCategory, classify, wait_seconds
from app.services.telegram.media_sender import MediaMissing, MediaSender
from app.services.telegram.sent_check import IN_FLIGHT, find_sent, refused

log = logging.getLogger(__name__)

FLOOD_WAIT_MARGIN = 5
PEER_FLOOD_PAUSE = timedelta(hours=24)
NETWORK_RETRY_DELAY = 60
MAX_ATTEMPTS = 3
SPAM_CODES = {"PEER_FLOOD", "ACCOUNT_RESTRICTED"}

# The person cannot be written to: final for that person (code shown in the panel).
_PERSON_ERRORS = {
    "UserPrivacyRestrictedError": "PRIVACY",  # only contacts / nobody may write to them
    "UserIsBlockedError": "BLOCKED",  # they blocked the account
    "YouBlockedUserError": "BLOCKED_BY_US",
    "InputUserDeactivatedError": "USER_DELETED",
    "UserDeactivatedError": "USER_DELETED",
    "PeerIdInvalidError": "USER_NOT_FOUND",
    "UsernameNotOccupiedError": "USER_NOT_FOUND",
    "UsernameInvalidError": "USER_NOT_FOUND",
    "UserNotMutualContactError": "PRIVACY",
    "MessageNotModifiedError": "REJECTED",
}


@dataclass
class DirectOutcome:
    status: RecipientStatus
    code: str | None = None
    message: str | None = None
    release: bool = False  # back to the pool: another account (or the same one later) writes to this person
    retry_at: datetime | None = None  # the same account tries again then (the person stays queued for it)
    account_dead: bool = False
    account_frozen: bool = False  # Telegram froze the account (ADR-065): the worker marks it
    spam_check: bool = False  # PeerFlood / restricted: the worker asks @SpamBot about the account
    spam_flood: bool = False


def _now() -> datetime:
    return datetime.now(UTC)


class NotAUser(Exception):
    """The name belongs to a group or a channel, not to a person."""


async def resolve(client: TelegramClient, recipient: CampaignRecipient) -> tuple[InputPeerUser, bool]:
    """The person as this account can write to them, and whether a contact was added for it (to be removed again).
    A username is looked up; a phone is imported as a contact. `UsernameNotOccupied` / `ValueError` mean "not found"."""
    if recipient.kind == "phone":
        result = await client(
            ImportContactsRequest(
                [InputPhoneContact(random.randint(1, 2**62), recipient.value, first_name=recipient.value, last_name="")]
            )
        )
        users = list(getattr(result, "users", []))
        if not users:
            raise tg_errors.PeerIdInvalidError(None)  # no Telegram account on this number
        user = users[0]
        return InputPeerUser(user.id, user.access_hash), True
    try:
        peer = await client.get_input_entity(recipient.value)
    except ValueError as exc:  # Telethon: "No user has ... as username"
        raise tg_errors.UsernameNotOccupiedError(None) from exc
    if not isinstance(peer, InputPeerUser):
        raise NotAUser(recipient.value)
    return peer, False


class DirectSender:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def _finish(self, rec: CampaignRecipient, outcome: DirectOutcome) -> DirectOutcome:
        if outcome.release:
            rec.status, rec.account_id, rec.scheduled_at = RecipientStatus.PENDING, None, None
        else:
            rec.status = outcome.status
            if outcome.retry_at is not None:
                rec.scheduled_at = outcome.retry_at
        rec.error_code, rec.error_text = outcome.code, outcome.message
        await self.db.commit()
        return outcome

    async def _sent_before(self, client: TelegramClient, peer: InputPeerUser, rec: CampaignRecipient,
                           post: Post) -> Any | None:  # fmt: skip
        """The message of an earlier attempt that was cut off after its request went to Telegram (ADR-067)."""
        if rec.send_started_at is None:
            return None
        found = await find_sent(client, peer, rec.send_started_at, post.text, bool(post.media))
        if found is None:
            rec.send_started_at = None  # it never went out: this attempt sends it
        else:
            log.info("Recipient %s: an interrupted attempt delivered it (message %s), not sent again", rec.id, found.id)
        return found

    async def _account_trouble(
        self, exc: BaseException, account: TgAccount, rec: CampaignRecipient
    ) -> DirectOutcome | None:
        """FloodWait / PeerFlood / a dead session: the account's problem, not the person's."""
        info = classify(exc)
        now = _now()
        if info.category == ErrorCategory.ACCOUNT_FROZEN:  # another account writes to the person
            return DirectOutcome(RecipientStatus.PENDING, info.code, info.message, release=True, account_frozen=True)
        if info.category == ErrorCategory.ACCOUNT_PAUSE:
            seconds = wait_seconds(exc)
            pause = timedelta(seconds=seconds + FLOOD_WAIT_MARGIN) if seconds else PEER_FLOOD_PAUSE
            account.status, account.paused_until, account.last_error = AccountStatus.PAUSED, now + pause, info.code
            account_event(self.db, account.id, AccountEventType.FLOOD_WAIT, code=info.code,
                          seconds=int(pause.total_seconds()), during="direct")  # fmt: skip
            outcome = DirectOutcome(RecipientStatus.PENDING, info.code, f"{info.message}. {info.hint}", release=True)
            if info.code in SPAM_CODES:
                outcome.spam_check = True
            elif spam.flood_needs_check(seconds):
                outcome.spam_check = outcome.spam_flood = True
            return outcome
        if info.category == ErrorCategory.ACCOUNT_DEAD:
            account_event(self.db, account.id, AccountEventType.STATUS_CHANGED, old=account.status, new="dead")
            account.status, account.last_error = AccountStatus.DEAD, info.code
            return DirectOutcome(RecipientStatus.PENDING, info.code, info.message, release=True, account_dead=True)
        if info.category == ErrorCategory.RETRY and rec.attempts < MAX_ATTEMPTS:
            if rec.send_started_at is not None:  # failed mid-send: only this account can tell whether it went out
                retry_at = max(now + timedelta(seconds=NETWORK_RETRY_DELAY), rec.send_started_at + IN_FLIGHT)
                return DirectOutcome(RecipientStatus.QUEUED, info.code, info.message, retry_at=retry_at)
            return DirectOutcome(RecipientStatus.PENDING, info.code, info.message, release=True)
        return None

    async def send(self, recipient_id: int, client: TelegramClient | None = None) -> DirectOutcome:
        rec = await self.db.get(CampaignRecipient, recipient_id)
        if rec is None:
            raise LookupError(f"Recipient #{recipient_id} not found")
        if rec.status not in (RecipientStatus.QUEUED, RecipientStatus.PENDING):
            return DirectOutcome(rec.status, rec.error_code)  # sent / failed / skipped already
        campaign = await self.db.get(Campaign, rec.campaign_id)
        account = await self.db.get(TgAccount, rec.account_id) if rec.account_id else None
        post = await self.db.get(Post, rec.post_id) if rec.post_id else None
        if campaign is None or account is None or post is None:
            return await self._finish(rec, DirectOutcome(RecipientStatus.PENDING, release=True))
        rec.attempts += 1

        if campaign.status != CampaignStatus.ACTIVE or not campaign.direct_enabled:
            return await self._finish(rec, DirectOutcome(RecipientStatus.SKIPPED, "CAMPAIGN_NOT_ACTIVE"))
        if post.is_blocked:
            return await self._finish(
                rec, DirectOutcome(RecipientStatus.SKIPPED, "POST_BLOCKED", "Blocked by moderation")
            )
        hit = await find_in_content(self.db, post.text, post.entities)
        if hit is not None:
            message = f"The post contains a forbidden {hit.kind.value}: {hit.pattern}"
            return await self._finish(rec, DirectOutcome(RecipientStatus.SKIPPED, STOP_WORD, message))
        content = validate_post(post.text, post.entities, post.media, is_premium=account.is_premium,
                                premium_fallback=post.premium_fallback)  # fmt: skip
        if not content.ok:
            first = content.errors[0]
            return await self._finish(rec, DirectOutcome(RecipientStatus.FAILED, first.code, first.message))
        gate = await send_gate(self.db, campaign.user_id, _now())
        if gate is not None and gate.retry_at is None:
            return await self._finish(
                rec, DirectOutcome(RecipientStatus.SKIPPED, gate.code, "The subscription has ended")
            )
        if gate is not None:
            return await self._finish(rec, DirectOutcome(RecipientStatus.PENDING, gate.code, release=True))
        if plan_limits.enforced():  # the plan's private messages a day
            limit = (await get_entitlement(self.db, campaign.user_id)).limit(LimitKind.DIRECT_PER_DAY)
            if limit is not None and await plan_usage.count_direct(self.db, campaign.user_id, _now()) >= limit:
                return await self._finish(rec, DirectOutcome(RecipientStatus.PENDING, "PLAN_LIMIT", release=True))
        if await direct.retry_time(self.db, account, _now()) is not None:  # the account's own hourly / daily limit
            return await self._finish(rec, DirectOutcome(RecipientStatus.PENDING, "ACCOUNT_LIMIT", release=True))

        own_client = client is None
        client = client or client_for_account(account)
        added_contact: InputPeerUser | None = None
        sending = False  # this attempt's request is on its way to Telegram
        try:
            if own_client:
                await client.connect()
            peer, added = await resolve(client, rec)
            if added:
                added_contact = peer
            rec.tg_user_id = peer.user_id
            message = await self._sent_before(client, peer, rec, post)
            if message is None:
                tl_entities = entities_to_tl(content.entities)
                silent = bool(campaign.silent)
                # Saved before the request goes out: a worker stopped before the answer is recorded leaves it set, and
                # the next attempt looks in the chat instead of writing twice (ADR-067). The attempt counts from here.
                rec.send_started_at = _now()
                await self.db.commit()
                sending = True
                if post.media:
                    sender = MediaSender(self.db, client, account.id)
                    message = await sender.send(
                        peer, post.media, post.text, tl_entities, silent=silent, comment_to=None
                    )
                else:
                    message = await client.send_message(
                        peer, post.text, formatting_entities=tl_entities, link_preview=True, silent=silent
                    )
        except NotAUser:
            return await self._finish(
                rec, DirectOutcome(RecipientStatus.FAILED, "NOT_A_USER", "It is a group or a channel")
            )
        except MediaMissing as exc:
            rec.send_started_at = None  # found missing before anything was asked of Telegram
            return await self._finish(rec, DirectOutcome(RecipientStatus.FAILED, "MEDIA_MISSING", str(exc)))
        except Exception as exc:  # noqa: BLE001 - every Telegram / network error is classified and recorded
            if sending and refused(exc):
                rec.send_started_at = None  # Telegram refused it: nothing went out
            person = _PERSON_ERRORS.get(type(exc).__name__)
            if person is not None:
                return await self._finish(rec, DirectOutcome(RecipientStatus.FAILED, person, type(exc).__name__))
            outcome = await self._account_trouble(exc, account, rec)
            if outcome is None:
                info = classify(exc)
                outcome = DirectOutcome(RecipientStatus.FAILED, info.code, f"{info.message}. {info.hint}")
            return await self._finish(rec, outcome)
        finally:
            if added_contact is not None:  # the phone was added to the contacts only to write: remove it again
                try:
                    await client(DeleteContactsRequest([InputUser(added_contact.user_id, added_contact.access_hash)]))
                except Exception as exc:  # noqa: BLE001 - best effort
                    log.info("Contact of recipient %s not removed: %s", rec.id, exc)
            if own_client:
                await client.disconnect()

        now = _now()
        sent_at = now if sending else (getattr(message, "date", None) or now)  # found: when Telegram got it
        rec.tg_message_id, rec.sent_at, rec.send_started_at = message.id, sent_at, None
        spam.note_success(account)
        if account.status == AccountStatus.PAUSED and (account.paused_until is None or account.paused_until <= now):
            account.status, account.paused_until = AccountStatus.ACTIVE, None
        return await self._finish(rec, DirectOutcome(RecipientStatus.SENT))
