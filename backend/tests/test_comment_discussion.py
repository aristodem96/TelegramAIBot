"""A channel that lets only members of its discussion group comment: the account joins the group before the comment
(the last sync said it is not there) or after Telegram refused a guest (the sync is out of date)."""

from types import SimpleNamespace

from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl.functions.channels import GetFullChannelRequest, JoinChannelRequest

from app.models import AccountChat, Chat, Publication, TgAccount
from app.models.enums import AccountStatus, ChatType, PublicationStatus
from app.services.posting.validator import preflight
from app.services.telegram.publisher import Publisher

from tests.test_interrupted_sends import Client, Telegram, publication  # isort: skip

DISCUSSION = 9


class Channel(Client):
    """The account's connection to a channel whose discussion group it is not in (unless `in_group`)."""

    def __init__(self, tg: Telegram, *, in_group=False, join_error=None, guests_refused=False) -> None:
        super().__init__(tg)
        self.in_group, self.join_error, self.guests_refused = in_group, join_error, guests_refused
        self.joins = 0

    async def __call__(self, request):
        if isinstance(request, GetFullChannelRequest):
            group = SimpleNamespace(id=DISCUSSION, left=not self.in_group)
            return SimpleNamespace(full_chat=SimpleNamespace(linked_chat_id=DISCUSSION), chats=[group])
        assert isinstance(request, JoinChannelRequest) and request.channel.id == DISCUSSION
        self.joins += 1
        if self.join_error is not None:
            raise self.join_error
        self.in_group = True
        return SimpleNamespace(chats=[])

    async def send_message(self, peer, text, comment_to=None, **kw):
        if self.guests_refused and not self.in_group:
            self.sends += 1
            raise tg_errors.ChatGuestSendForbiddenError(None)
        return await super().send_message(peer, text, comment_to=comment_to, **kw)


async def comment(db, *, join_required: bool) -> tuple[int, AccountChat]:
    pub_id = await publication(db, comment=True)
    pub = await db.get(Publication, pub_id)
    link = await db.scalar(
        select(AccountChat).where(AccountChat.account_id == pub.account_id, AccountChat.chat_id == pub.chat_id)
    )
    link.rights = {**link.rights, "join_required": join_required}
    await db.commit()
    return pub_id, link


def test_not_being_in_the_discussion_group_does_not_stop_a_comment() -> None:
    account = TgAccount(user_id=1, tg_user_id=1, session_enc="x", status=AccountStatus.ACTIVE)
    chat = Chat(tg_chat_id=-1001, type=ChatType.CHANNEL, title="C", linked_chat_id=-1009)
    link = AccountChat(account_id=1, chat_id=1, is_member=True,
                       rights={"send_text": True, "comments_enabled": True, "join_required": True})  # fmt: skip
    check = preflight(account, link, chat, "hi", [])
    assert check.ok and [w.code for w in check.warnings] == ["JOIN_REQUIRED"]


async def test_the_account_joins_the_discussion_group_and_comments(db) -> None:
    tg = Telegram()
    pub_id, link = await comment(db, join_required=True)
    client = Channel(tg)
    outcome = await Publisher(db).publish(pub_id, client)
    assert outcome.status == PublicationStatus.SENT and client.joins == 1 and len(tg.messages) == 1
    assert link.rights["join_required"] is False  # the next comment does not join again


async def test_a_group_that_admits_by_request_fails_the_comment_for_this_account(db) -> None:
    tg = Telegram()
    pub_id, _ = await comment(db, join_required=True)
    client = Channel(tg, join_error=tg_errors.InviteRequestSentError(None))
    outcome = await Publisher(db).publish(pub_id, client)
    pub = await db.get(Publication, pub_id)
    assert outcome.status == PublicationStatus.FAILED and outcome.code == "JOIN_REQUIRED" and outcome.fallback
    assert client.sends == 0 and pub.send_started_at is None  # nothing went out


async def test_a_guest_refused_after_an_old_sync_joins_and_comments_once_more(db) -> None:
    tg = Telegram()
    pub_id, _ = await comment(db, join_required=False)
    client = Channel(tg, guests_refused=True)
    outcome = await Publisher(db).publish(pub_id, client)
    assert outcome.status == PublicationStatus.SENT and client.joins == 1 and client.sends == 2
    assert len(tg.messages) == 1
