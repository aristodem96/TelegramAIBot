from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl.functions.channels import LeaveChannelRequest
from telethon.tl.functions.messages import DeleteChatUserRequest

from app.models import AccountChat, AccountEvent, AuditLog, Chat, Problem, TgAccount, User
from app.models.enums import AccountEventType, AccountStatus, ChatType, ProblemSeverity, ProblemType
from app.services.posting.exclusions import exclusion_suggestions
from app.services.telegram.errors import ErrorCategory
from app.services.telegram.leave import auto_leave_due, due_auto_leaves, is_write_forbidden, leave_chat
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


def test_a_chat_that_takes_stars_for_a_message_is_a_chat_we_cannot_write_to() -> None:
    """The owner's log: `403 ALLOW_PAYMENT_REQUIRED_1` (paid messages) came out as "TG_FORBIDDEN, contact support"."""
    exc = tg_errors.RPCError(request=None, message="ALLOW_PAYMENT_REQUIRED_1", code=403)
    info = classify(exc)
    assert (info.code, info.category) == ("PAID_MESSAGES", ErrorCategory.CHAT_FORBIDDEN)
    assert is_write_forbidden(exc)
    assert (
        classify(tg_errors.RPCError(request=None, message="SOMETHING_NEW", code=403)).code == "TG_RPC"
    )  # others stay unknown

    publisher, pub, account, link = make()
    first = publisher._apply_error(exc, info, pub, account, link)
    assert link.write_forbidden_errors == 1 and not first.leave_candidate
    second = publisher._apply_error(exc, info, pub, account, link)
    assert (
        second.leave_candidate and second.code == "PAID_MESSAGES"
    )  # two in a row: the account leaves, if the owner allowed it


# ---- strikes from our own check of the stored rights, verified before leaving ----


_n = iter(range(1, 1000))


async def seed_rights(db, rights, *, auto_leave=True, media=False, **link_fields):
    from datetime import UTC, datetime

    from app.models import Post, Publication
    from app.models.enums import PublicationStatus

    n = next(_n)
    user = User(email=f"r{n}@x.io", auto_leave_forbidden_chats=auto_leave)
    db.add(user)
    await db.flush()
    account = TgAccount(user_id=user.id, tg_user_id=100 + n, session_enc="x", status=AccountStatus.ACTIVE)
    chat = Chat(tg_chat_id=-1001234567890 - n, type=ChatType.SUPERGROUP, title="SG")
    post = Post(user_id=user.id, text="hi", media=[{"type": "photo", "media_id": 1}] if media else None)
    db.add_all([account, chat, post])
    await db.flush()
    link = AccountChat(
        account_id=account.id, chat_id=chat.id, access_hash=7, is_member=True, rights=rights, **link_fields
    )
    db.add(link)
    await db.commit()

    async def attempt():
        pub = Publication(user_id=user.id, account_id=account.id, chat_id=chat.id, post_id=post.id,
                          scheduled_at=datetime.now(UTC), status=PublicationStatus.PENDING)  # fmt: skip
        db.add(pub)
        await db.commit()
        from app.services.telegram.publisher import Publisher

        return await Publisher(db).publish(pub.id)

    return user, account, chat, link, attempt


async def test_a_chat_where_the_stored_rights_forbid_text_counts_and_is_left_after_two(db):
    """Such a pair never reaches Telegram, so it was never counted and never left (found by looking at the code)."""
    _, _, _, link, attempt = await seed_rights(db, {"send_text": False})
    first = await attempt()
    await db.refresh(link)
    assert first.code == "TEXT_FORBIDDEN" and not first.leave_candidate
    assert (link.write_forbidden_errors, link.consecutive_errors) == (1, 1)
    second = await attempt()
    assert second.leave_candidate and second.leave_reason == "auto_rights"  # the leave job reads the rights again first


async def test_what_is_not_a_refusal_of_text_is_not_counted(db):
    _, _, _, media_link, media_attempt = await seed_rights(db, {"send_text": False}, media=True)
    await media_attempt()
    await db.refresh(media_link)
    assert media_link.write_forbidden_errors == 0  # a post with media refused for its media says nothing about text
    _, _, _, excluded, excluded_attempt = await seed_rights(db, {"send_text": False}, is_excluded=True)
    await excluded_attempt()
    await db.refresh(excluded)
    assert excluded.write_forbidden_errors == 0  # already out of rotation


class LiveTg(FakeTg):
    """The account's view of one chat: `get_entity` answers like Telegram, with the rights of this moment."""

    def __init__(self, entity=None, error=None, leave_error=None):
        super().__init__(leave_error)
        self.entity, self.get_error = entity, error

    async def get_entity(self, peer):
        if self.get_error:
            raise self.get_error
        return self.entity


def supergroup(*, text_banned):
    from telethon.tl.types import Channel, ChatBannedRights, ChatPhotoEmpty

    return Channel(
        id=1234567890, title="SG", photo=ChatPhotoEmpty(), date=None, megagroup=True, access_hash=7,
        default_banned_rights=ChatBannedRights(until_date=None, send_messages=text_banned),
    )  # fmt: skip


async def test_before_it_leaves_for_stored_rights_the_account_asks_telegram_and_stays_if_it_may_write_now(db):
    _, account, chat, link, _ = await seed_rights(
        db, {"send_text": False}, write_forbidden_errors=2, consecutive_errors=2
    )
    tg = LiveTg(supergroup(text_banned=False))
    result = await leave_chat(db, tg, account, chat.id, reason="auto", auto=True, verify_rights=True)
    await db.refresh(link)
    assert (result.status, result.reason) == ("skipped", "RIGHTS_OK")
    assert link.is_member and not link.is_excluded and link.rights["send_text"] is True  # the stored rights were old
    assert (link.write_forbidden_errors, link.consecutive_errors) == (0, 0) and tg.requests == []  # nothing was left


async def test_it_leaves_when_telegram_confirms_that_text_is_forbidden(db):
    _, account, chat, link, _ = await seed_rights(db, {"send_text": False}, write_forbidden_errors=2)
    tg = LiveTg(supergroup(text_banned=True))
    result = await leave_chat(db, tg, account, chat.id, reason="auto", auto=True, verify_rights=True)
    await db.refresh(link)
    assert result.status == "left" and not link.is_member and link.excluded_reason == "left: auto"
    assert isinstance(tg.requests[0], LeaveChannelRequest)


async def test_it_does_not_leave_what_it_could_not_verify(db):
    _, account, chat, link, _ = await seed_rights(db, {"send_text": False}, write_forbidden_errors=2)
    tg = LiveTg(error=ConnectionError("network"))
    result = await leave_chat(db, tg, account, chat.id, reason="auto", auto=True, verify_rights=True)
    await db.refresh(link)
    assert (result.status, result.reason) == ("skipped", "NOT_VERIFIED") and link.is_member and tg.requests == []


async def test_a_refusal_of_telegram_itself_needs_no_second_look(db):
    """`ChatWriteForbidden` and the paid messages come FROM Telegram: no rights are read again (paid messages would
    show "may write" and the account would never leave)."""
    _, account, chat, link, _ = await seed_rights(db, {"send_text": True}, write_forbidden_errors=2)
    tg = LiveTg(supergroup(text_banned=False))
    result = await leave_chat(db, tg, account, chat.id, reason="auto", auto=True)  # no verify_rights
    assert result.status == "left"


def test_a_closed_forum_topic_is_a_known_reason_not_a_spam_symptom_and_counts_as_write_forbidden() -> None:
    """The owner's log: `400 TOPIC_CLOSED` came out as "TG_BADREQUEST, contact support" - and, being a bare BadRequest,
    fed the "unexplained BadRequests in a row = spam block" counter."""
    from app.services.telegram import spam
    from app.services.telegram.errors import is_unexplained_bad_request

    exc = tg_errors.BadRequestError(request=None, message="TOPIC_CLOSED", code=400)
    info = classify(exc)
    assert (info.code, info.category) == ("TOPIC_CLOSED", ErrorCategory.CHAT_FORBIDDEN)
    assert not is_unexplained_bad_request(exc) and is_write_forbidden(exc)
    assert is_unexplained_bad_request(tg_errors.BadRequestError(request=None, message="SOMETHING_NEW", code=400))
    publisher, pub, account, link = make()
    for _ in range(5):  # closed topics in five groups must not make the account "suspected of a spam block"
        assert not spam.note_error(account, exc)
    assert (account.bad_request_streak or 0) == 0
    publisher._apply_error(exc, info, pub, account, link)
    assert publisher._apply_error(exc, info, pub, account, link).leave_candidate  # two in a row: leaves, if allowed


# ---- the problem closes at once; a refused leave does not leave it hanging (owner, 2026-11-21) ----


async def open_problem(db, account, chat):
    problem = Problem(user_id=account.user_id, key=f"chat_access_lost:{account.id}:{chat.id}",
                      type=ProblemType.CHAT_ACCESS_LOST, severity=ProblemSeverity.SERIOUS,
                      account_id=account.id, chat_id=chat.id)  # fmt: skip
    db.add(problem)
    await db.commit()
    return problem


async def test_leaving_closes_the_chat_problem_at_once(db) -> None:
    _, account, sg, _ = await seed(db)
    problem = await open_problem(db, account, sg)
    result = await leave_chat(db, FakeTg(), account, sg.id, reason="manual", actor_user_id=account.user_id)
    assert result.status == "left"
    await db.refresh(problem)
    assert problem.resolved_at is not None and problem.resolution == "left"


async def test_a_leave_telegram_refuses_excludes_the_group_and_closes_the_problem(db) -> None:
    _, account, sg, _ = await seed(db)
    problem = await open_problem(db, account, sg)
    result = await leave_chat(db, FakeTg(error=tg_errors.ChatAdminRequiredError(None)), account, sg.id,
                              reason="manual", actor_user_id=account.user_id)  # fmt: skip
    assert result.status == "failed"
    link = await db.scalar(
        select(AccountChat).where(AccountChat.account_id == account.id, AccountChat.chat_id == sg.id)
    )
    assert link.is_excluded and link.excluded_reason.startswith("leave failed")  # no more sends there
    await db.refresh(problem)
    assert problem.resolved_at is not None and problem.resolution == "excluded"


async def test_the_tick_finds_chats_to_leave_whose_strikes_came_earlier(db) -> None:
    """Auto-leave switched on after the failures (or no more sends there): the worker still leaves (2026-11-21)."""
    user, account, sg, _group = await seed(db, auto_leave=False)
    assert await due_auto_leaves(db) == []  # the option is off: nothing
    user.auto_leave_forbidden_chats = True
    await db.commit()
    assert await due_auto_leaves(db) == [(account.id, sg.id)]  # 2 strikes; the other group has none
    channel = Chat(tg_chat_id=-1009, type=ChatType.CHANNEL, title="read-only channel")
    db.add(channel)
    await db.flush()
    db.add(AccountChat(account_id=account.id, chat_id=channel.id, is_member=True, write_forbidden_errors=5))
    await db.commit()
    assert await due_auto_leaves(db) == [(account.id, sg.id)]  # a channel without comments is kept
    live = LiveTg(supergroup(text_banned=True))
    result = await leave_chat(db, live, account, sg.id, reason="auto_rights", auto=True, verify_rights=True)
    assert result.status == "left" and await due_auto_leaves(db) == []
