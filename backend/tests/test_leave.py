from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl.functions.channels import LeaveChannelRequest
from telethon.tl.functions.messages import DeleteChatUserRequest

from app.models import AccountChat, AccountEvent, AuditLog, Chat, TgAccount, User
from app.models.enums import AccountEventType, AccountStatus, ChatType
from app.services.posting.exclusions import exclusion_suggestions
from app.services.telegram.leave import auto_leave_due, is_write_forbidden, leave_chat
from tests.test_publisher import classify, make


class FakeTg:
    def __init__(self, error=None):
        self.error = error
        self.requests = []

    async def __call__(self, request):
        self.requests.append(request)
        if self.error:
            raise self.error
        return True


def test_write_forbidden_errors() -> None:
    assert is_write_forbidden(tg_errors.ChatWriteForbiddenError(None))
    assert is_write_forbidden(tg_errors.UserBannedInChannelError(None))
    assert not is_write_forbidden(tg_errors.ChatSendMediaForbiddenError(None))  # text may still be allowed
    assert not is_write_forbidden(tg_errors.SlowModeWaitError(None, capture=30))


def test_publisher_counts_write_forbidden_and_flags_candidate() -> None:
    publisher, pub, account, link = make()
    exc = tg_errors.ChatWriteForbiddenError(None)
    first = publisher._apply_error(exc, classify(exc), pub, account, link)
    assert link.write_forbidden_errors == 1 and not first.leave_candidate
    second = publisher._apply_error(exc, classify(exc), pub, account, link)
    assert link.write_forbidden_errors == 2 and second.leave_candidate  # threshold 2
    media = tg_errors.ChatSendMediaForbiddenError(None)
    assert not publisher._apply_error(media, classify(media), pub, account, link).leave_candidate
    assert link.write_forbidden_errors == 2  # media-only errors are not counted


def test_auto_leave_skips_read_only_channels() -> None:
    link = AccountChat(write_forbidden_errors=5)
    assert auto_leave_due(link, Chat(type=ChatType.SUPERGROUP, tg_chat_id=-1001))
    assert auto_leave_due(link, Chat(type=ChatType.CHANNEL, tg_chat_id=-1002, linked_chat_id=-1003))
    assert not auto_leave_due(link, Chat(type=ChatType.CHANNEL, tg_chat_id=-1002))  # used for activity
    assert not auto_leave_due(AccountChat(write_forbidden_errors=1), Chat(type=ChatType.GROUP, tg_chat_id=-5))


async def seed(db, auto_leave=False):
    user = User(email="u@x.io", auto_leave_forbidden_chats=auto_leave)
    db.add(user)
    await db.flush()
    account = TgAccount(user_id=user.id, tg_user_id=1, session_enc="x", status=AccountStatus.ACTIVE)
    supergroup = Chat(tg_chat_id=-1001234567890, type=ChatType.SUPERGROUP, title="SG")
    group = Chat(tg_chat_id=-4321, type=ChatType.GROUP, title="G")
    db.add_all([account, supergroup, group])
    await db.flush()
    db.add_all([
        AccountChat(account_id=account.id, chat_id=supergroup.id, access_hash=77, is_member=True,
                    write_forbidden_errors=2, consecutive_errors=3),
        AccountChat(account_id=account.id, chat_id=group.id, is_member=True, write_forbidden_errors=0),
    ])  # fmt: skip
    await db.commit()
    return user, account, supergroup, group


async def test_manual_leave_supergroup_and_group(db) -> None:
    user, account, supergroup, group = await seed(db)
    tg = FakeTg()
    result = await leave_chat(db, tg, account, supergroup.id, reason="manual", actor_user_id=user.id)
    assert result.status == "left"
    request = tg.requests[0]
    assert isinstance(request, LeaveChannelRequest) and request.channel.channel_id == 1234567890
    assert request.channel.access_hash == 77
    link = await db.scalar(select(AccountChat).where(AccountChat.chat_id == supergroup.id))
    assert not link.is_member and link.is_excluded and link.excluded_reason == "left: manual"
    event = await db.scalar(select(AccountEvent).where(AccountEvent.type == AccountEventType.CHAT_LEFT))
    assert event.data["chat_id"] == supergroup.id and event.data["auto"] is False
    assert (await db.scalar(select(AuditLog))).action == "chat.leave"

    await leave_chat(db, tg, account, group.id, reason="manual")
    assert isinstance(tg.requests[1], DeleteChatUserRequest) and tg.requests[1].chat_id == 4321
    assert (await leave_chat(db, tg, account, group.id, reason="manual")).status == "already_out"


async def test_auto_leave_only_when_enabled_and_due(db) -> None:
    user, account, supergroup, group = await seed(db, auto_leave=False)
    tg = FakeTg()
    assert (await leave_chat(db, tg, account, supergroup.id, reason="auto", auto=True)).reason == "AUTO_LEAVE_OFF"
    user.auto_leave_forbidden_chats = True
    await db.commit()
    assert (await leave_chat(db, tg, account, group.id, reason="auto", auto=True)).reason == "NOT_DUE"
    assert (await leave_chat(db, tg, account, supergroup.id, reason="auto", auto=True)).status == "left"
    assert len(tg.requests) == 1


async def test_leave_when_already_removed(db) -> None:
    _, account, supergroup, _ = await seed(db)
    result = await leave_chat(db, FakeTg(tg_errors.UserNotParticipantError(None)), account, supergroup.id,
                              reason="manual")  # fmt: skip
    assert result.status == "already_out"
    link = await db.scalar(select(AccountChat).where(AccountChat.chat_id == supergroup.id))
    assert not link.is_member


async def test_suggestions_show_write_forbidden(db) -> None:
    user, *_ = await seed(db)
    (suggestion,) = await exclusion_suggestions(db, user.id)
    assert suggestion.write_forbidden_errors == 2
