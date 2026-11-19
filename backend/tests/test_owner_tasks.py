"""Global tasks of the service owner (ADR-036): schedule, targets, runs, AI texts, sending, API."""

# ruff: noqa: F811  (the `world` fixture of the users tests is reused by name)

import itertools
import json
import random
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from telethon import errors as tg_errors
from telethon.tl import types as tl
from telethon.tl.functions.channels import GetFullChannelRequest, JoinChannelRequest

from app.core import crypto
from app.models import AccountChat, AiUsage, Chat, OwnerTask, OwnerTaskItem, OwnerTaskRun, Post, TgAccount
from app.models.enums import (
    AccountStatus,
    ChatType,
    OwnerContentKind,
    OwnerItemStatus,
    OwnerRunStatus,
    OwnerScheduleKind,
    OwnerTargetKind,
    OwnerTaskStatus,
    SpamStatus,
)
from app.services.owner_tasks import sender, service, texts
from app.services.owner_tasks.schedule import OwnerScheduleError, next_run_at, validate
from app.services.owner_tasks.targets import TargetError, parse_target
from app.services.telegram.accounts import ADMIN_PAUSE

from tests.test_admin_users import NOW, auth, last_audit, send, world  # isort: skip  # noqa: F401


def task_of(**kw) -> OwnerTask:
    base = dict(
        title="T", status=OwnerTaskStatus.ACTIVE, target_kind=OwnerTargetKind.CHAT, target="@coffee", auto_join=True,
        executors={"mode": "all"}, content_kind=OwnerContentKind.AI, ai_task="Say hi", ai_length="short",
        schedule_kind=OwnerScheduleKind.ONCE, timezone="UTC", delay_min=10, delay_max=10, runs_count=0,
    )  # fmt: skip
    base.update(kw)
    return OwnerTask(**base)


# ---- schedule ----


def test_once_runs_at_its_start_or_now_and_only_once() -> None:
    now = datetime(2026, 11, 9, 10, 0, tzinfo=UTC)
    assert next_run_at(task_of(), now) == now  # no start time: right away
    at = now + timedelta(hours=3)
    assert next_run_at(task_of(start_at=at), now) == at
    assert next_run_at(task_of(start_at=at, runs_count=1), now) is None


def test_daily_in_the_owner_time_zone() -> None:
    task = task_of(schedule_kind=OwnerScheduleKind.DAILY, daily_time="09:30", timezone="Europe/Kyiv")
    morning = datetime(2026, 11, 9, 6, 0, tzinfo=UTC)  # 08:00 in Kyiv
    assert next_run_at(task, morning) == datetime(2026, 11, 9, 7, 30, tzinfo=UTC)
    assert next_run_at(task, datetime(2026, 11, 9, 7, 30, tzinfo=UTC)) == datetime(2026, 11, 10, 7, 30, tzinfo=UTC)


def test_interval_keeps_to_the_hour_window_and_the_end_date() -> None:
    task = task_of(schedule_kind=OwnerScheduleKind.INTERVAL, interval_minutes=60, window_from=9, window_to=18)
    task.last_run_at = datetime(2026, 11, 9, 17, 30, tzinfo=UTC)
    assert next_run_at(task, task.last_run_at) == datetime(2026, 11, 10, 9, 0, tzinfo=UTC)  # 18:30 is outside
    task.last_run_at = datetime(2026, 11, 9, 10, 0, tzinfo=UTC)
    assert next_run_at(task, task.last_run_at) == datetime(2026, 11, 9, 11, 0, tzinfo=UTC)
    task.ends_at = datetime(2026, 11, 9, 10, 30, tzinfo=UTC)
    assert next_run_at(task, task.last_run_at) is None


def test_schedule_validation() -> None:
    for bad in (
        dict(schedule_kind=OwnerScheduleKind.DAILY, daily_time="9am"),
        dict(schedule_kind=OwnerScheduleKind.INTERVAL, interval_minutes=1),
        dict(window_from=9),
        dict(window_from=18, window_to=9),
        dict(delay_min=50, delay_max=10),
        dict(timezone="Mars/Base"),
    ):
        with pytest.raises(OwnerScheduleError):
            validate(task_of(**bad))


# ---- targets ----


def test_parse_targets() -> None:
    assert parse_target(OwnerTargetKind.CHAT, "https://t.me/coffee").link.value == "coffee"
    assert parse_target(OwnerTargetKind.CHAT, "t.me/+AbCdEf123").link.kind == "invite"
    post = parse_target(OwnerTargetKind.COMMENTS, "https://t.me/news_ch/123")
    assert (post.username, post.post_id) == ("news_ch", 123)
    assert parse_target(OwnerTargetKind.COMMENTS, "@news_ch").post_id is None  # the latest post
    assert parse_target(OwnerTargetKind.USER, "@bob_user").username == "bob_user"
    private = parse_target(OwnerTargetKind.COMMENTS, "https://t.me/c/3972232878/15")
    assert (private.channel_id, private.post_id) == (3972232878, 15)
    group = parse_target(OwnerTargetKind.CHAT, "t.me/c/4411820494/7")
    assert (group.channel_id, group.post_id) == (4411820494, None)
    for kind, raw in (
        (OwnerTargetKind.CHAT, "https://t.me/addlist/abcd"),
        (OwnerTargetKind.COMMENTS, "https://t.me/c/abc/45"),
        (OwnerTargetKind.USER, "https://t.me/c/123/45"),
        (OwnerTargetKind.COMMENTS, "t.me/news_ch/abc"),
        (OwnerTargetKind.USER, "t.me/bob_user/5"),
        (OwnerTargetKind.CHAT, "https://example.com/x"),
        (OwnerTargetKind.USER, ""),
    ):
        with pytest.raises(TargetError):
            parse_target(kind, raw)


# ---- runs ----


_tg_ids = itertools.count(1000)


async def add_accounts(db, user_id: int, n: int, **kw) -> list[TgAccount]:
    accounts = [
        TgAccount(user_id=user_id, tg_user_id=next(_tg_ids), session_enc=crypto.encrypt("S"), **kw) for _ in range(n)
    ]
    db.add_all(accounts)
    await db.flush()
    return accounts


async def test_run_takes_every_account_and_skips_the_ones_that_cannot_write(world) -> None:
    db = world.db
    extra = await add_accounts(db, world.bob.id, 5)
    extra[0].status = AccountStatus.DEAD
    extra[1].spam_status, extra[1].spam_until = SpamStatus.LIMITED, NOW + timedelta(days=2)
    extra[2].status, extra[2].paused_until, extra[2].last_error = (
        AccountStatus.PAUSED,
        NOW + timedelta(days=3),
        "FLOOD_WAIT",
    )
    extra[3].status, extra[3].paused_until, extra[3].last_error = (
        AccountStatus.PAUSED,
        NOW + timedelta(days=3),
        ADMIN_PAUSE,
    )
    task = task_of(content_kind=OwnerContentKind.POST, ai_task=None, created_by=world.owner.id)
    db.add(task)
    await db.flush()
    run = await service.start_run(db, task, NOW, random.Random(1))
    items = list(await db.scalars(select(OwnerTaskItem).where(OwnerTaskItem.run_id == run.id)))
    by_account = {i.account_id: i for i in items}
    assert by_account[extra[1].id].error_code == "SPAM_BLOCK"
    assert by_account[extra[2].id].error_code == "ACCOUNT_PAUSED"  # a Telegram pause longer than the run's day
    assert extra[0].id not in by_account  # dead accounts are not executors at all
    active = sorted((i for i in items if i.status == OwnerItemStatus.PENDING), key=lambda i: i.offset_seconds)
    assert extra[3].id in {i.account_id for i in active}  # the administration's pause does not stop the owner
    assert [i.offset_seconds for i in active] == [10 * k for k in range(len(active))]
    assert all(i.scheduled_at == NOW + timedelta(seconds=i.offset_seconds) for i in active)
    assert run.status == OwnerRunStatus.RUNNING and task.next_run_at is None and task.runs_count == 1


async def test_executor_filters(world) -> None:
    db = world.db
    accounts = await add_accounts(db, world.bob.id, 2, is_premium=True, phone_country="UA")
    await db.commit()
    preview = await service.preview_executors(db, {"mode": "filter", "premium": True, "countries": ["ua"]})
    assert preview == {"accounts": 2, "users": 1, "skipped": 0}
    pro = await service.preview_executors(db, {"mode": "filter", "plan_codes": ["pro"]})
    assert pro["users"] == 2  # bob and anna (a trial has Pro limits, ADR-058) — the users of Pro with accounts
    picked = await service.preview_executors(db, {"mode": "accounts", "account_ids": [accounts[0].id]})
    assert picked["accounts"] == 1
    assert (await service.preview_executors(db, {"mode": "all"}))["accounts"] == 5


async def test_stop_all_cancels_everything_left(world) -> None:
    db = world.db
    task = task_of(content_kind=OwnerContentKind.POST, ai_task=None)
    db.add(task)
    await db.flush()
    run = await service.start_run(db, task, NOW)
    await db.commit()
    tasks, items = await service.stop_all(db, NOW)
    await db.commit()
    await db.refresh(run)
    assert tasks == 1 and items == 3 and run.status == OwnerRunStatus.STOPPED and task.status == OwnerTaskStatus.STOPPED
    assert not await service.due_items(db, NOW + timedelta(hours=1), timedelta(minutes=1), 100)


async def test_items_of_an_old_run_expire(world) -> None:
    db = world.db
    task = task_of(content_kind=OwnerContentKind.POST, ai_task=None)
    db.add(task)
    await db.flush()
    run = await service.start_run(db, task, NOW)
    await db.commit()
    assert len(await service.due_items(db, NOW + timedelta(minutes=5), timedelta(minutes=1), 100)) == 3
    assert not await service.due_items(db, NOW + timedelta(hours=25), timedelta(minutes=1), 100)
    await db.refresh(run)
    assert run.status == OwnerRunStatus.DONE and task.status == OwnerTaskStatus.DONE


async def test_paused_task_items_wait(world) -> None:
    db = world.db
    task = task_of(content_kind=OwnerContentKind.POST, ai_task=None)
    db.add(task)
    await db.flush()
    await service.start_run(db, task, NOW)
    service.pause_task(task)
    await db.commit()
    assert not await service.due_items(db, NOW + timedelta(minutes=5), timedelta(minutes=1), 100)
    service.resume_task(task, NOW)
    assert len(await service.due_items(db, NOW + timedelta(minutes=5), timedelta(minutes=1), 100)) == 3


# ---- AI texts ----


class FakeMessages:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        n = int(kwargs["messages"][0]["content"].split("Write ")[-1].split(" different")[0])
        start = sum(1 for _ in self.calls) * 10
        body = json.dumps({"variants": [f"Hello number {start + i}" for i in range(n)]})
        usage = SimpleNamespace(
            input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=0
        )
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=body)], stop_reason="end_turn",
                               model="claude-haiku-5-5", usage=usage)  # fmt: skip


async def test_prepare_run_writes_a_different_text_for_every_account(world) -> None:
    db = world.db
    await add_accounts(db, world.bob.id, 9)  # 12 accounts in all: 5 + 5 + 2 variants
    task = task_of(created_by=world.owner.id, ai_tone="friendly", ai_language="Ukrainian")
    db.add(task)
    await db.flush()
    run = await service.start_run(db, task, NOW)
    await db.commit()
    assert run.status == OwnerRunStatus.PREPARING
    client = SimpleNamespace(messages=FakeMessages())
    assert (await texts.prepare_run(db, run.id, client)).startswith("ready")
    items = list(await db.scalars(select(OwnerTaskItem).where(OwnerTaskItem.run_id == run.id)))
    assert len(items) == 12 and len({i.text for i in items}) == 12
    assert all(i.status == OwnerItemStatus.PENDING and i.scheduled_at for i in items)
    prompt = client.messages.calls[0]["messages"][0]["content"]
    assert "Telegram group chat" in prompt and "Ukrainian" in prompt and "200 characters" in prompt
    usage = list(await db.scalars(select(AiUsage).where(AiUsage.user_id == world.owner.id)))
    assert len(usage) == 3 and {u.kind for u in usage} == {"owner_task"}  # not counted by any plan quota


# ---- sending ----


def channel(id_, username, left=False, broadcast=False):
    return tl.Channel(id=id_, title=username, photo=tl.ChatPhotoEmpty(), date=NOW, megagroup=not broadcast,
                      broadcast=broadcast, left=left, username=username, access_hash=id_ * 10)  # fmt: skip


class FakeClient:
    def __init__(self, entities=None, handlers=None, send_errors=None):
        self.entities = entities or {}
        self.handlers = handlers or {}
        self.send_errors = list(send_errors or [])
        self.requests: list = []
        self.sent: list[dict] = []

    async def __call__(self, request):
        self.requests.append(request)
        result = self.handlers.get(type(request))
        return result(request) if callable(result) else result

    async def get_entity(self, username):
        return self.entities[username]

    async def get_messages(self, peer, limit):
        replies = tl.MessageReplies(replies=0, replies_pts=0, comments=True)
        return [tl.Message(id=77, peer_id=tl.PeerChannel(5), date=NOW, message="post", replies=replies)]

    async def send_message(self, peer, text, **kw):
        if self.send_errors:
            raise self.send_errors.pop(0)
        self.sent.append(dict(peer=peer, text=text, **kw))
        return SimpleNamespace(id=500 + len(self.sent))


async def item_for(world, task: OwnerTask, **account_kw):
    db = world.db
    account = (await add_accounts(db, world.bob.id, 1, **account_kw))[0]
    task.executors = {"mode": "accounts", "account_ids": [account.id]}
    db.add(task)
    await db.flush()
    run = await service.start_run(db, task, NOW)
    item = await db.scalar(select(OwnerTaskItem).where(OwnerTaskItem.run_id == run.id))
    item.text, item.entities = "Hi all", []
    item.status = OwnerItemStatus.PENDING
    await db.commit()
    return item, account


async def test_send_to_a_group_joins_first(world) -> None:
    task = task_of(created_by=world.owner.id)
    item, account = await item_for(world, task)
    client = FakeClient(
        {"coffee": channel(5, "coffee", left=True)}, {JoinChannelRequest: tl.Updates([], [], [], NOW, 0)}
    )
    out = await sender.deliver(world.db, item, task, account, client, NOW)
    assert out.status == OwnerItemStatus.SENT and item.joined and item.message_link == "https://t.me/coffee/501"
    assert client.sent[0]["text"] == "Hi all" and client.sent[0]["comment_to"] is None
    assert task.status == OwnerTaskStatus.DONE  # the only item of a one-time task


async def test_not_a_member_without_joining_is_skipped(world) -> None:
    task = task_of(auto_join=False)
    item, account = await item_for(world, task)
    client = FakeClient({"coffee": channel(5, "coffee", left=True)})
    out = await sender.deliver(world.db, item, task, account, client, NOW)
    assert out.status == OwnerItemStatus.SKIPPED and item.error_code == "NOT_MEMBER" and not client.sent


async def test_comment_joins_the_discussion_when_only_members_comment(world) -> None:
    task = task_of(target_kind=OwnerTargetKind.COMMENTS, target="https://t.me/news_ch")
    item, account = await item_for(world, task)
    group = channel(6, "news_chat")
    full = SimpleNamespace(full_chat=SimpleNamespace(linked_chat_id=6), chats=[group])
    client = FakeClient(
        {"news_ch": channel(5, "news_ch", broadcast=True)},
        {GetFullChannelRequest: full, JoinChannelRequest: tl.Updates([], [], [], NOW, 0)},
        send_errors=[tg_errors.ChatGuestSendForbiddenError(None)],
    )
    out = await sender.deliver(world.db, item, task, account, client, NOW)
    assert out.status == OwnerItemStatus.SENT and item.joined
    assert client.sent[0]["comment_to"] == 77 and item.message_link == "https://t.me/news_ch/77?comment=501"


async def test_flood_wait_pauses_the_account_and_retries_after_it(world) -> None:
    task = task_of(target_kind=OwnerTargetKind.USER, target="@bob_user")
    item, account = await item_for(world, task)
    client = FakeClient({"bob_user": tl.User(id=9)}, send_errors=[tg_errors.FloodWaitError(None, capture=120)])
    out = await sender.deliver(world.db, item, task, account, client, NOW)
    assert out.status == OwnerItemStatus.RETRY and item.scheduled_at == NOW + timedelta(seconds=125)
    assert account.status == AccountStatus.PAUSED and account.paused_until == item.scheduled_at
    assert service.telegram_pause(account, NOW)


async def test_premium_emoji_become_regular_for_accounts_without_premium(world) -> None:
    db = world.db
    post = Post(user_id=world.owner.id, text="Hi 😀", premium_fallback=True,
                entities=[{"type": "custom_emoji", "offset": 3, "length": 2, "document_id": 42}])  # fmt: skip
    db.add(post)
    await db.flush()
    task = task_of(content_kind=OwnerContentKind.POST, post_id=post.id, ai_task=None)
    item, account = await item_for(world, task)
    client = FakeClient({"coffee": channel(5, "coffee")})
    out = await sender.deliver(db, item, task, account, client, NOW)
    assert out.status == OwnerItemStatus.SENT and client.sent[0]["formatting_entities"] == []


# ---- API ----

BODY = {"title": "Hello", "target_kind": "chat", "target": "@coffee", "content_kind": "ai", "ai_task": "Say hi"}


async def test_only_the_owner_manages_global_tasks(world) -> None:
    assert (await world.c.get("/api/v1/admin/owner-tasks", headers=auth(world.admin))).status_code == 403
    assert (await send(world, "POST", "/owner-tasks", BODY, who=world.anna)).status_code == 403


async def test_create_pause_resume_stop_and_audit(world) -> None:
    r = await send(world, "POST", "/owner-tasks", BODY, who=world.owner)
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["status"] == "active" and task["next_run_at"] and task["executors"]["mode"] == "all"
    assert (await last_audit(world.db, "admin.owner_task.create")).data["target"] == "@coffee"
    tid = task["id"]
    assert (await send(world, "POST", f"/owner-tasks/{tid}/pause", who=world.owner)).json()["status"] == "paused"
    assert (await send(world, "POST", f"/owner-tasks/{tid}/resume", who=world.owner)).json()["status"] == "active"
    assert (await send(world, "POST", f"/owner-tasks/{tid}/stop", who=world.owner)).json()["status"] == "stopped"
    assert (await send(world, "DELETE", f"/owner-tasks/{tid}", who=world.owner)).status_code == 204
    for action in ("pause", "resume", "stop", "delete"):
        assert await last_audit(world.db, f"admin.owner_task.{action}") is not None


async def test_create_validation(world) -> None:
    cases = [
        ({**BODY, "target": "https://t.me/addlist/abcd"}, "INVALID_TARGET"),
        ({**BODY, "ai_task": " "}, "AI_TASK_REQUIRED"),
        ({**BODY, "content_kind": "post"}, "POST_REQUIRED"),
        ({**BODY, "executors": {"mode": "accounts"}}, "NO_EXECUTORS"),
        ({**BODY, "schedule_kind": "daily"}, "INVALID_SCHEDULE"),
    ]
    for body, code in cases:
        r = await send(world, "POST", "/owner-tasks", body, who=world.owner)
        assert r.status_code == 422 and r.json()["code"] == code, (code, r.text)


async def test_detail_items_preview_and_stop_all(world) -> None:
    r = await send(world, "POST", "/owner-tasks", {**BODY, "content_kind": "ai"}, who=world.owner)
    tid = r.json()["id"]
    task = await world.db.get(OwnerTask, tid)
    run = await service.start_run(world.db, task, datetime.now(UTC))
    await world.db.commit()
    detail = (await world.c.get(f"/api/v1/admin/owner-tasks/{tid}", headers=auth(world.owner))).json()
    assert detail["runs"][0]["counts"] == {"waiting": 3}
    items = (
        await world.c.get(f"/api/v1/admin/owner-tasks/{tid}/runs/{run.id}/items", headers=auth(world.owner))
    ).json()
    assert len(items) == 3 and {i["user_email"] for i in items} == {"anna@x.io", "bob@x.io"}
    preview = (await send(world, "POST", "/owner-tasks/executors/preview", {"mode": "all"}, who=world.owner)).json()
    assert preview == {"accounts": 3, "users": 2, "skipped": 0}
    options = (await world.c.get("/api/v1/admin/owner-tasks/options", headers=auth(world.owner))).json()
    assert {p["code"] for p in options["plans"]} >= {"pro", "start"}
    stop = (await send(world, "POST", "/owner-tasks/stop-all", who=world.owner)).json()
    assert stop == {"tasks": 1, "items": 3}
    listed = (await world.c.get("/api/v1/admin/owner-tasks", headers=auth(world.owner))).json()
    assert listed[0]["status"] == "stopped" and listed[0]["last_run"]["status"] == "stopped"
    assert (await world.db.scalar(select(OwnerTaskRun).where(OwnerTaskRun.id == run.id))) is not None


async def test_private_channel_by_its_link_needs_membership(world) -> None:
    db = world.db
    channel_row = Chat(tg_chat_id=-1003972232878, type=ChatType.CHANNEL, title="Private")
    db.add(channel_row)
    await db.flush()
    task = task_of(target_kind=OwnerTargetKind.COMMENTS, target="https://t.me/c/3972232878")
    item, account = await item_for(world, task)
    client = FakeClient()
    out = await sender.deliver(db, item, task, account, client, NOW)
    assert out.status == OwnerItemStatus.SKIPPED and item.error_code == "NOT_MEMBER"  # no invite: cannot join

    task2 = task_of(target_kind=OwnerTargetKind.COMMENTS, target="https://t.me/c/3972232878")
    item2, account2 = await item_for(world, task2)
    db.add(AccountChat(account_id=account2.id, chat_id=channel_row.id, is_member=True, access_hash=555))
    await db.commit()
    out = await sender.deliver(db, item2, task2, account2, client, NOW)
    assert out.status == OwnerItemStatus.SENT and client.sent[0]["comment_to"] == 77
    assert client.sent[0]["peer"].access_hash == 555
    assert item2.message_link == "https://t.me/c/3972232878/77?comment=501"


async def test_late_items_keep_the_delay_between_accounts(world) -> None:
    db = world.db
    task = task_of(content_kind=OwnerContentKind.POST, ai_task=None)
    db.add(task)
    await db.flush()
    await service.start_run(db, task, NOW)  # 3 items at +0, +10, +20 s
    later = NOW + timedelta(minutes=5)
    items = await service.due_items(db, later, timedelta(minutes=1), 100)
    service.keep_gaps(items, later)
    assert sorted(i.scheduled_at for i in items) == [later + timedelta(seconds=s) for s in (0, 10, 20)]


async def test_a_session_that_died_on_connecting_fails_the_item_once(world) -> None:
    task = task_of()
    item, account = await item_for(world, task)
    result = await sender.session_dead(world.db, item.id, account.id, tg_errors.AuthKeyDuplicatedError(None))
    item = await world.db.get(OwnerTaskItem, item.id)
    account = await world.db.get(TgAccount, account.id)
    task = await world.db.get(OwnerTask, task.id)
    assert result.startswith("failed") and item.status == OwnerItemStatus.FAILED
    assert account.status == AccountStatus.DEAD and task.status == OwnerTaskStatus.DONE
