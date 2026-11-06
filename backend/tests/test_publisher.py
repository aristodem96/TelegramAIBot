from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from telethon import errors as tg_errors
from telethon.tl.types import InputPeerChannel, InputPeerChat

from app.models import AccountChat, Chat, Publication, TgAccount
from app.models.enums import AccountStatus, ChatType, PublicationStatus
from app.services.posting.validator import ValidationResult
from app.services.telegram.errors import ErrorCategory, classify
from app.services.telegram.publisher import Publisher, input_peer


class FakeDB:
    def __init__(self) -> None:
        self.added: list[Any] = []

    def add(self, obj: Any) -> None:
        self.added.append(obj)


def make() -> tuple[Publisher, Publication, TgAccount, AccountChat]:
    pub = Publication(attempts=1)
    account = TgAccount(id=1, status=AccountStatus.ACTIVE)
    link = AccountChat(chat_id=5, consecutive_errors=0, is_member=True)
    return Publisher(FakeDB()), pub, account, link  # type: ignore[arg-type]


def test_input_peer_supergroup_and_group() -> None:
    link = AccountChat(access_hash=777)
    peer = input_peer(Chat(tg_chat_id=-1001234567890, type=ChatType.SUPERGROUP), link)
    assert isinstance(peer, InputPeerChannel) and peer.channel_id == 1234567890 and peer.access_hash == 777
    peer = input_peer(Chat(tg_chat_id=-4567, type=ChatType.GROUP), AccountChat())
    assert isinstance(peer, InputPeerChat) and peer.chat_id == 4567


def test_input_peer_requires_access_hash() -> None:
    with pytest.raises(LookupError):
        input_peer(Chat(tg_chat_id=-1001234567890, type=ChatType.SUPERGROUP), AccountChat(access_hash=None))


def test_classify_known_unknown_and_network() -> None:
    assert classify(tg_errors.ChatWriteForbiddenError(request=None)).code == "CHAT_WRITE_FORBIDDEN"
    unknown = tg_errors.RPCError(request=None, message="SOMETHING_NEW", code=400)
    assert classify(unknown).category == ErrorCategory.UNKNOWN
    assert classify(ConnectionError("reset")).category == ErrorCategory.RETRY


def test_flood_wait_pauses_account_and_reschedules() -> None:
    publisher, pub, account, link = make()
    exc = tg_errors.FloodWaitError(request=None, capture=120)
    outcome = publisher._apply_error(exc, classify(exc), pub, account, link)
    assert outcome.status == PublicationStatus.RETRY
    assert account.status == AccountStatus.PAUSED
    assert account.paused_until is not None
    assert timedelta(seconds=120) < account.paused_until - datetime.now(UTC) <= timedelta(seconds=126)


def test_banned_in_group_marks_link() -> None:
    publisher, pub, account, link = make()
    exc = tg_errors.UserBannedInChannelError(request=None)
    outcome = publisher._apply_error(exc, classify(exc), pub, account, link)
    assert outcome.status == PublicationStatus.FAILED
    assert link.is_member is False and link.consecutive_errors == 1


def test_dead_session_marks_account() -> None:
    publisher, pub, account, link = make()
    exc = tg_errors.AuthKeyUnregisteredError(request=None)
    outcome = publisher._apply_error(exc, classify(exc), pub, account, link)
    assert outcome.status == PublicationStatus.FAILED and account.status == AccountStatus.DEAD


def test_validation_outcomes() -> None:
    publisher, *_ = make()
    r = ValidationResult()
    r.error("SLOW_MODE", "slow", retry_after=30)
    assert publisher._from_validation(r).status == PublicationStatus.RETRY
    r.error("TEXT_FORBIDDEN", "no")
    assert publisher._from_validation(r).status == PublicationStatus.FAILED
    ex = ValidationResult()
    ex.error("EXCLUDED", "excluded")
    assert publisher._from_validation(ex).status == PublicationStatus.SKIPPED


def test_unexplained_bad_requests_hold_account_for_spam_check(monkeypatch) -> None:
    from app.services.telegram import spam

    monkeypatch.setattr(spam.get_settings(), "spam_suspect_threshold", 2)
    publisher, pub, account, link = make()
    exc = tg_errors.BadRequestError(None, "SOMETHING_UNKNOWN")
    first = publisher._apply_error(exc, classify(exc), pub, account, link)
    assert first.status == PublicationStatus.FAILED and not first.spam_check and account.status == AccountStatus.ACTIVE
    second = publisher._apply_error(exc, classify(exc), pub, account, link)
    assert second.status == PublicationStatus.RETRY and second.code == "SPAM_SUSPECTED" and second.spam_check
    assert account.status == AccountStatus.PAUSED and account.last_error == "SPAM_SUSPECTED"
    assert second.retry_at == account.paused_until


def test_peer_flood_asks_spambot() -> None:
    publisher, pub, account, link = make()
    exc = tg_errors.PeerFloodError(None)
    outcome = publisher._apply_error(exc, classify(exc), pub, account, link)
    assert outcome.status == PublicationStatus.RETRY and outcome.spam_check
    exc = tg_errors.FloodWaitError(None, capture=30)
    assert not publisher._apply_error(exc, classify(exc), pub, account, link).spam_check  # short: not worth it
    exc = tg_errors.FloodWaitError(None, capture=900)
    outcome = publisher._apply_error(exc, classify(exc), pub, account, link)
    assert outcome.spam_check and outcome.spam_flood  # right away: a "mute" lasts until the account messages SpamBot
