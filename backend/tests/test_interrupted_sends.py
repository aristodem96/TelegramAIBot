"""A send cut off after its request went to Telegram (a deploy, a crash) is never posted twice (ADR-067).

The worker is stopped in the middle of a send: Telegram already has the message, the database does not know it yet.
The next attempt must find the message in the chat and record it instead of sending it again; when the request never
left, it sends as usual."""

# ruff: noqa: F811  (the `world` fixture of the owner task tests is reused by name)

import asyncio
import contextlib
import itertools
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from telethon import errors as tg_errors
from telethon.tl import types as tl
from telethon.tl.types import InputPeerUser

from app.models import AccountChat, Chat, OwnerTaskItem, Post, Publication, TgAccount, User
from app.models.enums import AccountStatus, ChatType, OwnerItemStatus, PublicationStatus, RecipientStatus
from app.services.owner_tasks import sender as owner_sender
from app.services.owner_tasks import service as owner_service
from app.services.telegram.direct_sender import DirectSender
from app.services.telegram.publisher import Publisher
from app.services.telegram.sent_check import CLOCK_MARGIN, IN_FLIGHT, find_sent, is_the_post, refused
from app.workers import tg_worker
from app.workers.tg_worker import WorkerSettings

from tests.test_admin_users import NOW, world  # isort: skip  # noqa: F401
from tests.test_direct import queued, world as dm_world  # isort: skip
from tests.test_owner_tasks import channel, item_for, task_of  # isort: skip

CHANNEL_POST = 77  # the channel post comments go under


class Telegram:
    """What Telegram holds: the messages the account sent, as a history request reads them back."""

    def __init__(self) -> None:
        self.messages: list[SimpleNamespace] = []

    def store(self, peer, text, reply_to=None) -> SimpleNamespace:
        message = SimpleNamespace(id=1000 + len(self.messages), out=True, message=text, media=None, peer=peer,
                                  reply_to=reply_to, date=datetime.now(UTC).replace(microsecond=0))  # fmt: skip
        self.messages.append(message)
        return message


class Client:
    """The account's connection. `cut`: the worker stops right after Telegram stored the message ("after"), or before
    the request left ("before"); `error`: Telegram answers the send with it (after storing the message when
    `stored` is set: a network failure mid-request)."""

    def __init__(self, tg: Telegram, cut=None, error=None, stored=False, entities=None) -> None:
        self.tg, self.cut, self.error, self.stored, self.entities = tg, cut, error, stored, entities or {}
        self.sends = 0
        self.history_reads: list[dict] = []

    async def send_message(self, peer, text, comment_to=None, **kw):
        self.sends += 1
        if self.cut == "before":
            raise asyncio.CancelledError()
        if self.error is not None and not self.stored:
            raise self.error
        message = self.tg.store(peer, text, reply_to=comment_to)
        if self.error is not None:
            raise self.error
        if self.cut == "after":
            raise asyncio.CancelledError()  # the answer is never recorded
        return message

    async def get_messages(self, peer, limit=None, offset_date=None, reverse=False, reply_to=None, **kw):
        if not reverse:  # the channel's latest posts: where to comment
            replies = tl.MessageReplies(replies=0, replies_pts=0, comments=True)
            return [tl.Message(id=CHANNEL_POST, peer_id=tl.PeerChannel(5), date=NOW, message="news", replies=replies)]
        self.history_reads.append(dict(offset_date=offset_date, reply_to=reply_to, limit=limit))
        after = [m for m in self.tg.messages if offset_date is None or m.date > offset_date]
        return [m for m in after if m.peer == peer and m.reply_to == reply_to][:limit]

    async def get_input_entity(self, name):
        return InputPeerUser(4242, 7)

    async def get_entity(self, username):
        return self.entities[username]


async def stopped(attempt) -> None:
    """The worker stops in the middle of the attempt: nothing after the cut is recorded."""
    with pytest.raises(asyncio.CancelledError):
        await attempt


async def restart(db) -> None:
    """A new worker process: nothing but the database is left."""
    await db.rollback()
    db.expunge_all()


# ---- the check itself ----


def test_what_counts_as_the_post() -> None:
    mine = SimpleNamespace(out=True, message="  Fresh coffee\n every  morning ", media=None)
    assert is_the_post(mine, "Fresh coffee every morning", has_media=False)  # Telegram trims; spaces compared loosely
    assert not is_the_post(SimpleNamespace(out=False, message="Fresh coffee every morning", media=None),
                           "Fresh coffee every morning", has_media=False)  # fmt: skip  # someone else's message
    assert not is_the_post(mine, "Other text", has_media=False)
    photo = SimpleNamespace(out=True, message="", media=object())
    assert is_the_post(photo, "", has_media=True) and not is_the_post(photo, "", has_media=False)


def test_only_a_refusal_proves_nothing_went_out() -> None:
    assert refused(tg_errors.FloodWaitError(None, capture=30))  # 420
    assert refused(tg_errors.ChatWriteForbiddenError(None))  # 403
    assert refused(tg_errors.UserPrivacyRestrictedError(None))  # 400
    assert not refused(ConnectionError("reset"))  # the request may have reached Telegram
    assert not refused(tg_errors.RPCError(None, "Timeout", code=-503))  # Telegram itself may have stored it
    assert not refused(tg_errors.ServerError(None, "INTERNAL", code=500))


async def test_the_chat_is_read_from_the_mark_on() -> None:
    tg = Telegram()
    peer = InputPeerUser(1, 2)
    since = datetime.now(UTC)
    client = Client(tg)
    assert await find_sent(client, peer, since, "hi", False) is None
    assert client.history_reads == [dict(offset_date=since - CLOCK_MARGIN, reply_to=None, limit=20)]
    sent = tg.store(peer, "hi")
    assert await find_sent(client, peer, since, "hi", False) is sent
    assert await find_sent(client, peer, sent.date + CLOCK_MARGIN + timedelta(seconds=1), "hi", False) is None


def test_a_deploy_lets_the_sends_in_flight_finish() -> None:
    compose = (Path(__file__).parents[2] / "deploy" / "docker-compose.prod.yml").read_text()
    worker = compose.split("\n  worker:\n", 1)[1].split("\n  backup:\n", 1)[0]
    grace = re.search(r"stop_grace_period: (\d+)s", worker)
    assert grace is not None and 10 <= WorkerSettings.job_completion_wait < int(grace.group(1))


# ---- a group send and a channel comment ----

_n = itertools.count(1)


async def publication(db, *, comment=False) -> int:
    n = next(_n)
    user = User(email=f"cut{n}@x.io")
    db.add(user)
    await db.flush()
    account = TgAccount(user_id=user.id, tg_user_id=500 + n, session_enc="x", status=AccountStatus.ACTIVE)
    chat = Chat(tg_chat_id=-1001234500000 - n, type=ChatType.CHANNEL if comment else ChatType.SUPERGROUP, title="C",
                linked_chat_id=-1009 if comment else None)  # fmt: skip
    post = Post(user_id=user.id, text="Fresh coffee every morning", entities=[])
    db.add_all([account, chat, post])
    await db.flush()
    rights = {"send_text": True, "comments_enabled": True}
    db.add(AccountChat(account_id=account.id, chat_id=chat.id, access_hash=7, is_member=True, rights=rights))
    pub = Publication(user_id=user.id, account_id=account.id, chat_id=chat.id, post_id=post.id,
                      scheduled_at=datetime.now(UTC), status=PublicationStatus.PENDING)  # fmt: skip
    db.add(pub)
    await db.commit()
    return pub.id


@pytest.mark.parametrize("comment", [False, True], ids=["group", "channel comment"])
async def test_a_post_cut_off_after_telegram_took_it_is_not_sent_again(db, comment) -> None:
    tg = Telegram()
    pub_id = await publication(db, comment=comment)
    await stopped(Publisher(db).publish(pub_id, Client(tg, cut="after")))
    await restart(db)
    pub = await db.get(Publication, pub_id)
    assert pub.status == PublicationStatus.PENDING and pub.send_started_at is not None and pub.attempts == 1
    assert pub.reply_to_post_id == (CHANNEL_POST if comment else None)  # kept for the check

    again = Client(tg)
    outcome = await Publisher(db).publish(pub_id, again)
    assert outcome.status == PublicationStatus.SENT and again.sends == 0 and len(tg.messages) == 1  # once only
    assert again.history_reads[0]["reply_to"] == (CHANNEL_POST if comment else None)  # the comments thread is read
    assert (pub.tg_message_id, pub.sent_at, pub.send_started_at) == (tg.messages[0].id, tg.messages[0].date, None)


async def test_a_post_cut_off_before_the_request_left_is_sent_once(db) -> None:
    tg = Telegram()
    pub_id = await publication(db)
    await stopped(Publisher(db).publish(pub_id, Client(tg, cut="before")))
    await restart(db)
    again = Client(tg)
    outcome = await Publisher(db).publish(pub_id, again)
    assert outcome.status == PublicationStatus.SENT and again.sends == 1 and len(tg.messages) == 1
    assert len(again.history_reads) == 1  # looked first, found nothing, sent


async def test_a_network_failure_mid_send_is_checked_and_a_refusal_is_not(db) -> None:
    tg = Telegram()
    pub_id = await publication(db)
    lost = await Publisher(db).publish(pub_id, Client(tg, error=ConnectionError("reset"), stored=True))
    pub = await db.get(Publication, pub_id)
    assert lost.status == PublicationStatus.RETRY and pub.send_started_at is not None  # maybe sent: look first
    again = Client(tg)
    assert (await Publisher(db).publish(pub_id, again)).status == PublicationStatus.SENT
    assert again.sends == 0 and len(tg.messages) == 1

    tg2 = Telegram()
    pub2_id = await publication(db)
    flood = await Publisher(db).publish(pub2_id, Client(tg2, error=tg_errors.FloodWaitError(None, capture=30)))
    pub2 = await db.get(Publication, pub2_id)
    assert flood.status == PublicationStatus.RETRY and pub2.send_started_at is None  # refused: nothing to look for
    account = await db.get(TgAccount, pub2.account_id)
    account.status, account.paused_until = AccountStatus.ACTIVE, None  # the FloodWait is over
    await db.commit()
    later = Client(tg2)
    assert (await Publisher(db).publish(pub2_id, later)).status == PublicationStatus.SENT
    assert later.history_reads == [] and later.sends == 1  # no needless history request


# ---- a private message ----


async def test_a_private_message_cut_off_is_not_written_twice(db) -> None:
    camp, accs, posts = await dm_world(db, accounts=1)
    rec = await queued(db, camp, accs, posts)
    tg = Telegram()
    await stopped(DirectSender(db).send(rec.id, Client(tg, cut="after")))
    await restart(db)
    again = Client(tg)
    outcome = await DirectSender(db).send(rec.id, again)
    assert outcome.status == RecipientStatus.SENT and again.sends == 0 and len(tg.messages) == 1


async def test_a_network_failure_keeps_the_person_with_the_account_that_can_check(db) -> None:
    camp, accs, posts = await dm_world(db, accounts=2)
    rec = await queued(db, camp, accs, posts)
    tg = Telegram()
    out = await DirectSender(db).send(rec.id, Client(tg, error=ConnectionError("reset"), stored=True))
    assert not out.release and rec.status == RecipientStatus.QUEUED and rec.account_id == accs[0].id
    assert rec.scheduled_at > datetime.now(UTC) and rec.send_started_at is not None  # the same account, a bit later
    again = Client(tg)
    assert (await DirectSender(db).send(rec.id, again)).status == RecipientStatus.SENT
    assert again.sends == 0 and len(tg.messages) == 1


# ---- an item of a global owner task ----


async def test_an_owner_task_item_cut_off_is_not_sent_twice(world) -> None:
    db = world.db
    task = task_of(created_by=world.owner.id)
    item, account = await item_for(world, task)
    tg = Telegram()
    entities = {"coffee": channel(5, "coffee")}
    await stopped(owner_sender.deliver(db, item, task, account, Client(tg, cut="after", entities=entities), NOW))
    await restart(db)
    item = await db.get(OwnerTaskItem, item.id)
    task, account = await db.get(type(task), item.task_id), await db.get(TgAccount, item.account_id)
    again = Client(tg, entities=entities)
    out = await owner_sender.deliver(db, item, task, account, again, NOW)
    assert out.status == OwnerItemStatus.SENT and again.sends == 0 and len(tg.messages) == 1
    assert item.message_link == f"https://t.me/coffee/{tg.messages[0].id}"


# ---- the scheduler leaves a send under way to its job ----


class Jobs:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, tuple]] = []

    async def enqueue_job(self, name, *args, **kw):
        self.jobs.append((name, args))
        return object()


async def test_the_scheduler_leaves_a_send_under_way_to_its_job(db, monkeypatch) -> None:
    """The mark also counts the attempt, so the job id changes: queued again while its job is still sending, the send
    would get a second job that holds the account for a whole pause (and nothing else)."""
    pub_id = await publication(db)
    pub = await db.get(Publication, pub_id)
    camp, accs, posts = await dm_world(db, accounts=1, email="inflight@x.io")
    rec = await queued(db, camp, accs, posts)
    rec.scheduled_at = datetime.now(UTC) - timedelta(minutes=1)
    pub.send_started_at = rec.send_started_at = datetime.now(UTC)
    await db.commit()

    @contextlib.asynccontextmanager
    async def factory():
        yield db

    monkeypatch.setattr(tg_worker, "SessionFactory", factory)
    redis = Jobs()
    await tg_worker.tick({"redis": redis})
    assert ("publish", (pub_id,)) not in redis.jobs and ("direct_send", (rec.id,)) not in redis.jobs
    pub.send_started_at = rec.send_started_at = datetime.now(UTC) - IN_FLIGHT - timedelta(seconds=1)  # the job was lost
    await db.commit()
    await tg_worker.tick({"redis": redis})
    assert ("publish", (pub_id,)) in redis.jobs and ("direct_send", (rec.id,)) in redis.jobs


async def test_an_owner_task_item_under_way_is_not_queued_again(world) -> None:
    db = world.db
    item, _ = await item_for(world, task_of(created_by=world.owner.id))
    item.scheduled_at, item.send_started_at = NOW, NOW  # its time has come, a send is under way
    await db.commit()
    assert item not in await owner_service.due_items(db, NOW, timedelta(minutes=1), 100)
    item.send_started_at = NOW - IN_FLIGHT - timedelta(seconds=1)
    await db.commit()
    assert item in await owner_service.due_items(db, NOW, timedelta(minutes=1), 100)
