from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl import types as tl
from telethon.tl.functions.channels import GetFullChannelRequest, JoinChannelRequest
from telethon.tl.functions.chatlists import CheckChatlistInviteRequest, JoinChatlistInviteRequest
from telethon.tl.functions.messages import CheckChatInviteRequest, ImportChatInviteRequest

from app.models import JoinItem, TgAccount, User
from app.models.enums import AccountStatus, JoinItemStatus, JoinTaskStatus
from app.services.telegram.join_links import JoinLink, LinkKind, parse_link
from app.services.telegram.joiner import (
    JoinTaskError,
    cancel_join_task,
    classify_join_error,
    create_join_task,
    due_join_items,
    join_link,
    preview_link,
    run_join_item,
)

NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)


def channel(id_, title, left=True):
    return tl.Channel(id=id_, title=title, photo=tl.ChatPhotoEmpty(), date=NOW, megagroup=True, left=left,
                      access_hash=id_ * 10)  # fmt: skip


class FakeClient:
    """Answers Telegram requests from a handler map {RequestType: value | exception | callable}."""

    def __init__(self, handlers=None, entities=None):
        self.handlers = handlers or {}
        self.entities = entities or {}
        self.requests = []

    async def __call__(self, request):
        self.requests.append(request)
        result = self.handlers.get(type(request))
        if isinstance(result, BaseException):
            raise result
        return result(request) if callable(result) else result

    async def get_entity(self, username):
        value = self.entities[username]
        if isinstance(value, BaseException):
            raise value
        return value

    def sent(self, type_):
        return [r for r in self.requests if isinstance(r, type_)]


# ---- join_link / preview_link ----


async def test_join_public_group_and_already_member() -> None:
    client = FakeClient({JoinChannelRequest: tl.Updates([], [], [], NOW, 0)}, {"coffee": channel(1, "Coffee")})
    out = await join_link(client, parse_link("@coffee"))
    assert out.status == JoinItemStatus.JOINED and out.title == "Coffee" and len(client.sent(JoinChannelRequest)) == 1

    client = FakeClient(entities={"coffee": channel(1, "Coffee", left=False)})
    assert (await join_link(client, parse_link("@coffee"))).status == JoinItemStatus.ALREADY
    assert not client.requests


async def test_unknown_username_is_not_found_not_a_network_error() -> None:
    # Telethon raises a plain ValueError for a free username; retrying it would be pointless.
    client = FakeClient(entities={"nochat": ValueError('No user has "nochat" as username')})
    for call in (preview_link(client, parse_link("@nochat")), join_link(client, parse_link("@nochat"))):
        with pytest.raises(Exception) as caught:
            await call
        info = classify_join_error(caught.value)
        assert (info.code, info.action) == ("NOT_FOUND", "item")


async def test_join_username_of_user_fails() -> None:
    client = FakeClient(entities={"bob_user": tl.User(id=5)})
    with pytest.raises(Exception) as exc:
        await join_link(client, parse_link("@bob_user"))
    assert classify_join_error(exc.value).code == "NOT_A_GROUP"


async def test_join_invite_link_statuses() -> None:
    invite = tl.ChatInvite(title="Private", photo=tl.PhotoEmpty(0), participants_count=10, color=0)
    client = FakeClient({CheckChatInviteRequest: invite, ImportChatInviteRequest: tl.Updates([], [], [], NOW, 0)})
    out = await join_link(client, parse_link("https://t.me/+AbCd1234"))
    assert out.status == JoinItemStatus.JOINED and out.title == "Private"

    client = FakeClient(
        {CheckChatInviteRequest: invite, ImportChatInviteRequest: tg_errors.InviteRequestSentError(None)}
    )
    assert (await join_link(client, parse_link("https://t.me/+AbCd1234"))).status == JoinItemStatus.REQUESTED

    client = FakeClient({CheckChatInviteRequest: tl.ChatInviteAlready(chat=channel(2, "Mine", left=False))})
    assert (await join_link(client, parse_link("https://t.me/+AbCd1234"))).status == JoinItemStatus.ALREADY
    assert not client.sent(ImportChatInviteRequest)


def folder_invite():
    chats = [channel(11, "A"), channel(12, "B"), channel(13, "C")]
    peers = [tl.PeerChannel(c.id) for c in chats]
    return tl.chatlists.ChatlistInvite(title=tl.TextWithEntities("Shops", []), peers=peers, chats=chats, users=[])


async def test_join_chat_folder_with_filter() -> None:
    client = FakeClient(
        {CheckChatlistInviteRequest: folder_invite(), JoinChatlistInviteRequest: tl.Updates([], [], [], NOW, 0)}
    )
    preview = await preview_link(client, parse_link("https://t.me/addlist/Slug_123"))
    assert preview.title == "Shops" and [c.title for c in preview.chats] == ["A", "B", "C"]

    out = await join_link(
        client, parse_link("https://t.me/addlist/Slug_123"), chat_filter=[-1000000000011, -1000000000013]
    )
    assert out.status == JoinItemStatus.JOINED and out.joined_count == 2
    request = client.sent(JoinChatlistInviteRequest)[0]
    assert request.slug == "Slug_123" and [p.channel_id for p in request.peers] == [11, 13]


async def test_join_chat_folder_already_joined_adds_missing_only() -> None:
    chats = [channel(11, "A", left=False), channel(12, "B")]
    already = tl.chatlists.ChatlistInviteAlready(
        filter_id=2, missing_peers=[tl.PeerChannel(12)], already_peers=[tl.PeerChannel(11)], chats=chats, users=[]
    )
    client = FakeClient(
        {CheckChatlistInviteRequest: already, JoinChatlistInviteRequest: tl.Updates([], [], [], NOW, 0)}
    )
    out = await join_link(client, parse_link("https://t.me/addlist/Slug_123"))
    assert out.joined_count == 1 and [p.channel_id for p in client.sent(JoinChatlistInviteRequest)[0].peers] == [12]


def test_classify_folder_errors_by_message() -> None:
    exc = tg_errors.RPCError(None, "CHATLISTS_TOO_MUCH", 400)
    assert classify_join_error(exc).code == "CHATLISTS_TOO_MUCH" and classify_join_error(exc).action == "stop"
    assert classify_join_error(tg_errors.FloodWaitError(None, capture=30)).action == "wait"


# ---- tasks ----


async def seed(db, accounts=2):
    user = User(email="j@x.io")
    db.add(user)
    await db.flush()
    accs = [TgAccount(user_id=user.id, tg_user_id=100 + i, session_enc="x") for i in range(accounts)]
    db.add_all(accs)
    await db.flush()
    return user, accs


async def test_create_task_schedules_per_account(db) -> None:
    user, (a1, a2) = await seed(db)
    task = await create_join_task(db, user.id, [a1.id, a2.id], ["@coffee", "t.me/+AbCd1234", "@coffee"],
                                  interval_seconds=100, now=NOW)  # fmt: skip
    assert task.links == ["@coffee", "https://t.me/+AbCd1234"]  # duplicates removed
    plan = sorted((i.account_id, i.scheduled_at - NOW) for i in task.items)
    assert plan == [(a1.id, timedelta(0)), (a1.id, timedelta(seconds=100)),
                    (a2.id, timedelta(0)), (a2.id, timedelta(seconds=100))]  # fmt: skip


async def test_create_task_validates(db) -> None:
    user, (a1, _) = await seed(db)
    with pytest.raises(JoinTaskError):
        await create_join_task(db, user.id, [a1.id], ["https://example.com/x"])
    with pytest.raises(JoinTaskError):
        await create_join_task(db, user.id, [a1.id, 9999], ["@coffee"])


async def test_run_items_pacing_and_completion(db) -> None:
    user, (a1,) = await seed(db, accounts=1)
    task = await create_join_task(db, user.id, [a1.id], ["@coffee", "@tea_chat"], interval_seconds=60, now=NOW)
    await db.commit()
    first, second = sorted(task.items, key=lambda i: i.scheduled_at)
    client = FakeClient({JoinChannelRequest: tl.Updates([], [], [], NOW, 0)},
                        {"coffee": channel(1, "Coffee"), "tea_chat": channel(2, "Tea")})  # fmt: skip

    run = await run_join_item(db, first.id, client, now=NOW)
    assert run.result == "joined" and not run.sync_account

    # due early (e.g. re-enqueued): deferred to respect the account's interval
    run = await run_join_item(db, second.id, client, now=NOW + timedelta(seconds=10))
    assert run.result == "deferred" and second.scheduled_at == NOW + timedelta(seconds=60)

    run = await run_join_item(db, second.id, client, now=NOW + timedelta(seconds=60))
    assert run.result == "joined" and run.sync_account
    await db.refresh(task)
    assert task.status == JoinTaskStatus.DONE


async def test_flood_wait_pauses_account(db) -> None:
    user, (a1,) = await seed(db, accounts=1)
    task = await create_join_task(db, user.id, [a1.id], ["@coffee"], interval_seconds=60, now=NOW)
    await db.commit()
    client = FakeClient({JoinChannelRequest: tg_errors.FloodWaitError(None, capture=300)}, {"coffee": channel(1, "C")})
    run = await run_join_item(db, task.items[0].id, client, now=NOW)
    assert run.result == "deferred" and run.spam_check and run.spam_flood and a1.last_error == "FLOOD_WAIT"
    assert a1.status == AccountStatus.PAUSED and a1.paused_until == NOW + timedelta(seconds=305)
    assert task.items[0].status == JoinItemStatus.PENDING and task.items[0].scheduled_at == a1.paused_until
    assert await due_join_items(db, NOW + timedelta(seconds=10), 10) == []


async def test_stop_error_fails_remaining_items_of_account(db) -> None:
    user, (a1, a2) = await seed(db)
    task = await create_join_task(db, user.id, [a1.id, a2.id], ["@coffee", "@tea_chat"], interval_seconds=60, now=NOW)
    await db.commit()
    client = FakeClient({JoinChannelRequest: tg_errors.ChannelsTooMuchError(None)},
                        {"coffee": channel(1, "C"), "tea_chat": channel(2, "T")})  # fmt: skip
    first = next(i for i in task.items if i.account_id == a1.id and i.link == "@coffee")
    await run_join_item(db, first.id, client, now=NOW)
    statuses = {(i.account_id, i.link): (i.status, i.error_code) for i in await db.scalars(select(JoinItem))}
    assert statuses[(a1.id, "@coffee")] == (JoinItemStatus.FAILED, "CHANNELS_TOO_MUCH")
    assert statuses[(a1.id, "@tea_chat")] == (JoinItemStatus.FAILED, "CHANNELS_TOO_MUCH")
    assert statuses[(a2.id, "@coffee")] == (JoinItemStatus.PENDING, None)  # other accounts continue


async def test_cancel_task(db) -> None:
    user, (a1,) = await seed(db, accounts=1)
    task = await create_join_task(db, user.id, [a1.id], ["@coffee", "@tea_chat"], now=NOW)
    await db.commit()
    assert await cancel_join_task(db, task.id, now=NOW) == 2
    assert task.status == JoinTaskStatus.CANCELLED
    assert {i.status for i in task.items} == {JoinItemStatus.SKIPPED}


async def test_unexplained_bad_requests_defer_items_for_spam_check(db, monkeypatch) -> None:
    from app.services.telegram import spam

    monkeypatch.setattr(spam.get_settings(), "spam_suspect_threshold", 2)
    user, (a1,) = await seed(db, accounts=1)
    task = await create_join_task(db, user.id, [a1.id], ["@coffee", "@tea_chat", "@milk"], interval_seconds=0, now=NOW)
    await db.commit()
    error = tg_errors.BadRequestError(None, "SOMETHING_UNKNOWN")
    entities = {"coffee": channel(1, "C"), "tea_chat": channel(2, "T"), "milk": channel(3, "M")}
    client = FakeClient({JoinChannelRequest: error}, entities)
    items = sorted(task.items, key=lambda i: i.link)
    first = await run_join_item(db, items[0].id, client, now=NOW)
    assert first.result == "failed" and not first.spam_check
    second = await run_join_item(db, items[1].id, client, now=NOW)
    assert second.result == "deferred" and second.spam_check
    assert a1.status == AccountStatus.PAUSED and a1.last_error == "SPAM_SUSPECTED"
    assert items[1].status == JoinItemStatus.PENDING and items[1].scheduled_at == a1.paused_until


async def test_a_job_that_waited_for_the_account_sees_the_pause_the_jobs_ahead_of_it_set(db) -> None:
    """The bug of 2026-11-14: several FloodWait events a minute although the account was paused. The job read the
    account before it waited for it; the job ahead set the pause in the database, but this one kept its old copy."""
    user, (a1,) = await seed(db, accounts=1)
    task = await create_join_task(db, user.id, [a1.id], ["@coffee", "@tea_chat"], interval_seconds=60, now=NOW)
    await db.commit()
    second = sorted(task.items, key=lambda i: i.scheduled_at)[1]
    assert a1.status != AccountStatus.PAUSED and a1.last_join_at is None  # what the waiting job loaded earlier
    from sqlalchemy import update

    # the job ahead of it, in another session: joined at NOW and then met a FloodWait
    await db.execute(
        update(TgAccount)
        .where(TgAccount.id == a1.id)
        .values(status=AccountStatus.PAUSED, paused_until=NOW + timedelta(seconds=300), last_join_at=NOW)
    )
    client = FakeClient({JoinChannelRequest: tl.Updates([], [], [], NOW, 0)}, {"tea_chat": channel(2, "Tea")})
    run = await run_join_item(db, second.id, client, now=NOW + timedelta(seconds=70))
    assert run.result == "deferred"  # the pause holds: no request to Telegram, no new FloodWait
    assert client.requests == []  # nothing was asked of Telegram
    assert second.scheduled_at == NOW + timedelta(seconds=300)


# ---- a channel is joined with its discussion group (ADR-062) ----


async def test_a_channel_is_joined_with_its_discussion_group() -> None:
    news = tl.Channel(id=40, title="News", photo=tl.ChatPhotoEmpty(), date=None, broadcast=True, left=True,
                      access_hash=4)  # fmt: skip
    talk = channel(41, "News chat")
    full = SimpleNamespace(full_chat=SimpleNamespace(linked_chat_id=41), chats=[news, talk])
    client = FakeClient({JoinChannelRequest: True, GetFullChannelRequest: full}, {"news": news})
    outcome = await join_link(client, JoinLink(LinkKind.USERNAME, "news"))
    assert outcome.status == JoinItemStatus.JOINED and outcome.joined_count == 2
    assert [r.channel.id for r in client.sent(JoinChannelRequest)] == [40, 41]  # the channel, then its comments group

    news.left, talk.left = False, True  # in the channel already, not in its comments group
    client = FakeClient({JoinChannelRequest: True, GetFullChannelRequest: full}, {"news": news})
    assert (await join_link(client, JoinLink(LinkKind.USERNAME, "news"))).status == JoinItemStatus.JOINED

    refused = FakeClient(
        {JoinChannelRequest: True, GetFullChannelRequest: tg_errors.ChannelPrivateError(None)}, {"news": news}
    )
    news.left = True
    assert (await join_link(refused, JoinLink(LinkKind.USERNAME, "news"))).status == JoinItemStatus.JOINED  # no error
