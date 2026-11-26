"""The line before a block (ADR-064): every send counted, the windows before an incident, the risk by load."""

from datetime import UTC, datetime, timedelta

from app.models import AutoReply, OwnerTask, OwnerTaskItem, OwnerTaskRun, TgAccount, User
from app.models.enums import (
    AutoReplyStatus,
    OwnerContentKind,
    OwnerItemStatus,
    OwnerRunStatus,
    OwnerScheduleKind,
    OwnerTargetKind,
    UserRole,
)
from app.services.analytics import limits
from app.services.analytics.period import Period
from app.services.health import snapshots

from tests.test_auth import api  # isort: skip  # noqa: F401
from tests.test_telegram_login import bearer  # isort: skip

# ruff: noqa: F811

T0 = datetime(2026, 3, 1, tzinfo=UTC)


def test_the_peak_is_the_busiest_hour_of_the_day_before() -> None:
    tl = limits.Timeline()
    for minutes in (0, 10, 20, 70, 75, 80, 85, 90):  # 3 in the first hour, then 5 within 20 minutes
        tl.add("message", T0 + timedelta(minutes=minutes))
    tl.add("reply", T0 + timedelta(minutes=95))  # replies are sends too
    tl.add("join", T0 + timedelta(minutes=96))  # a join is not
    tl.sort()
    assert tl.peak(T0 + timedelta(hours=3), timedelta(hours=24)) == 6
    assert limits.Timeline().peak(T0, timedelta(hours=24)) == 0


async def test_auto_replies_and_the_owners_task_sends_are_counted(db) -> None:
    user = User(email="u@x.io")
    db.add(user)
    await db.flush()
    acc = TgAccount(user_id=user.id, tg_user_id=1, session_enc="x")
    db.add(acc)
    await db.flush()
    at = T0 + timedelta(hours=10)
    db.add_all(
        [
            AutoReply(user_id=user.id, account_id=acc.id, peer_tg_id=1, status=AutoReplyStatus.SENT, created_at=at),
            AutoReply(user_id=user.id, account_id=acc.id, peer_tg_id=2, status=AutoReplyStatus.FAILED, created_at=at),
        ]
    )
    for kind in (OwnerTargetKind.CHAT, OwnerTargetKind.COMMENTS, OwnerTargetKind.USER):
        task = OwnerTask(title="t", target_kind=kind, target="@x", content_kind=OwnerContentKind.AI,
                         schedule_kind=OwnerScheduleKind.ONCE)  # fmt: skip
        db.add(task)
        await db.flush()
        run = OwnerTaskRun(task_id=task.id, status=OwnerRunStatus.DONE, started_at=at)
        db.add(run)
        await db.flush()
        db.add_all(
            [
                OwnerTaskItem(
                    run_id=run.id, task_id=task.id, account_id=acc.id, status=OwnerItemStatus.SENT, sent_at=at
                ),
                OwnerTaskItem(run_id=run.id, task_id=task.id, account_id=acc.id, status=OwnerItemStatus.FAILED),
            ]
        )
    await db.commit()
    timelines, _ = await limits.load_timelines(db, [acc], Period(T0, T0 + timedelta(days=1), "UTC", "day"))
    amounts = timelines[acc.id].amounts(T0 + timedelta(days=1), timedelta(days=1))
    assert (amounts["reply"], amounts["message"], amounts["comment"], amounts["direct"]) == (1, 1, 1, 1)


def _world() -> tuple[list[TgAccount], dict[int, limits.Timeline], dict[int, list[limits.Incident]]]:
    """20 calm accounts: 5 posts a day for 20 days, never limited. 20 busy ones: 60 posts a day for 10 days, a PeerFlood
    in the evening of the last of them (and silence after it)."""
    accounts, timelines, incidents = [], {}, {}
    for i in range(40):
        acc = TgAccount(id=i + 1, user_id=1, tg_user_id=i + 1, session_enc="x", created_at=T0 - timedelta(days=100))
        line = limits.Timeline()
        busy = i >= 20
        for day in range(10 if busy else 20):
            start = T0 + timedelta(days=day, hours=10 if busy else 9)
            for k in range(60 if busy else 5):
                line.add("message", start + timedelta(seconds=55 * k))
        line.sort()
        accounts.append(acc)
        timelines[acc.id] = line
        incidents[acc.id] = [limits.Incident(T0 + timedelta(days=9, hours=20), "peer_flood")] if busy else []
    return accounts, timelines, incidents


def _line(lines, kind: str, window: str, age: str):
    return next(x for x in lines if (x.kind, x.window, x.age) == (kind, window, age))


def test_the_line_is_where_the_risk_jumps() -> None:
    accounts, timelines, incidents = _world()
    lines = limits.risk_lines(accounts, timelines, incidents, T0, T0 + timedelta(days=21))
    day = _line(lines, "all", "24h", "all")
    assert (day.status, day.line, day.base_risk) == ("found", 5, 0.0)  # 5 a day was safe, 60 a day was not
    assert day.incidents == 20 and day.accounts == 40
    jump = next(b for b in day.buckets if b.low == 51)
    assert jump.enough and jump.incidents == 20 and 0.05 < jump.risk < 0.2
    hour = _line(lines, "all", "1h", "all")
    assert (hour.status, hour.line) == ("found", 6)  # 5 within an hour: fine; 60 within an hour: blocks came
    assert _line(lines, "message", "24h", "90+").line == 5  # the same accounts are all 100 days old
    assert not any(x.age == "0-7" for x in lines)  # no account that young: no such slice
    direct = _line(lines, "direct", "24h", "all")
    assert direct.status == "few_data" and direct.line is None  # nobody wrote in private


def test_without_a_jump_the_line_is_what_was_tried_and_with_few_incidents_there_is_none() -> None:
    accounts, timelines, incidents = _world()
    calm = [a for a in accounts if not incidents[a.id]]
    lines = limits.risk_lines(calm, timelines, incidents, T0, T0 + timedelta(days=21))
    assert _line(lines, "all", "24h", "all").status == "few_data"  # no incident at all: no line, not "safe forever"
    few = {a.id: incidents[a.id] for a in accounts}
    for a in accounts[20:36]:  # only 4 busy accounts were limited
        few[a.id] = []
    assert _line(
        limits.risk_lines(accounts, timelines, few, T0, T0 + timedelta(days=21)), "all", "24h", "all"
    ).status == ("few_data")


async def test_the_snapshot_keeps_the_service_line_for_the_admin_and_the_card(db, api) -> None:
    owner = User(email="o@x.io", role=UserRole.OWNER)
    db.add(owner)
    await db.flush()
    now = datetime.now(UTC)
    acc = TgAccount(user_id=owner.id, tg_user_id=1, session_enc="x", created_at=now - timedelta(days=40))
    db.add(acc)
    await db.flush()
    db.add(AutoReply(user_id=owner.id, account_id=acc.id, peer_tg_id=1, status=AutoReplyStatus.SENT,
                     created_at=now - timedelta(minutes=30)))  # fmt: skip
    await db.commit()
    assert (await api.get("/api/v1/admin/health/limits", headers=bearer(owner))).json() is None  # not worked out yet
    await snapshots.take_snapshots(db, now)
    await db.commit()
    body = (await api.get("/api/v1/admin/health/limits", headers=bearer(owner))).json()
    assert body["computed_at"] and body["accounts"] == 1
    assert {(x["kind"], x["window"], x["age"]) for x in body["lines"]} >= {
        ("all", "24h", "all"),
        ("reply", "1h", "30-90"),
    }
    card = (await api.get(f"/api/v1/accounts/{acc.id}/health", headers=bearer(owner))).json()
    assert card["sent"]["1h"] == {"message": 0, "comment": 0, "direct": 0, "reply": 1, "all": 1}
    assert card["sent"]["7d"]["all"] == 1
    assert card["line"]["24h"] == {"status": "few_data", "line": None, "age": "30-90"}
    user = User(email="u@x.io")
    db.add(user)
    await db.commit()
    assert (await api.get("/api/v1/admin/health/limits", headers=bearer(user))).status_code == 403
