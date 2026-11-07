from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.core import crypto
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import (
    AccountChat,
    AccountEvent,
    Campaign,
    Chat,
    Post,
    Publication,
    TgAccount,
    User,
)
from app.models.enums import (
    AccountEventType,
    AccountStatus,
    CampaignStatus,
    ChatType,
    PublicationStatus,
    ScheduleType,
)
from app.services.analytics.period import InvalidPeriod, bucket_keys, resolve_period

S = PublicationStatus
# Fixed dates (no dependence on the clock). The user's zone is Kyiv: UTC+2 until the end of March 2026.
D1 = datetime(2026, 3, 10, tzinfo=UTC)
FROM = "2026-03-10T00:00:00+02:00"
TO = "2026-03-13T00:00:00+02:00"  # three local days: 10, 11, 12


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


# ---- period (no database) ----


def test_period_defaults_to_the_last_seven_local_days():
    now = datetime(2026, 3, 10, 23, 30, tzinfo=UTC)  # 01:30 on the 11th in Kyiv
    p = resolve_period(None, None, "Europe/Kyiv", now)
    assert p.end == datetime(2026, 3, 11, 22, 0, tzinfo=UTC)  # the end of the 11th, local
    assert p.start == datetime(2026, 3, 4, 22, 0, tzinfo=UTC)
    assert (p.bucket, p.tz_name) == ("day", "Europe/Kyiv")
    assert len(bucket_keys(p)) == 7


def test_period_reads_naive_times_in_the_user_zone_and_picks_hours_for_short_spans():
    p = resolve_period(datetime(2026, 3, 10, 0, 0), datetime(2026, 3, 11, 0, 0), "Europe/Kyiv")
    assert p.start == datetime(2026, 3, 9, 22, 0, tzinfo=UTC)
    assert p.bucket == "hour"
    assert len(bucket_keys(p)) == 24
    assert bucket_keys(p)[0] == "2026-03-10T00:00"


def test_period_rejects_empty_and_too_long_and_survives_an_unknown_zone():
    with pytest.raises(InvalidPeriod):
        resolve_period(datetime(2026, 3, 10, tzinfo=UTC), datetime(2026, 3, 10, tzinfo=UTC), "UTC")
    with pytest.raises(InvalidPeriod) as exc:
        resolve_period(datetime(2024, 1, 1, tzinfo=UTC), datetime(2026, 1, 1, tzinfo=UTC), "UTC")
    assert exc.value.params == {"max_days": 366}
    assert resolve_period(None, None, "Mars/Olympus").tz_name == "UTC"


# ---- API ----


@pytest.fixture
async def world(db):
    a = User(email="a@x.io", timezone="Europe/Kyiv")
    b = User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()

    def acct(user, i, **kw) -> TgAccount:
        return TgAccount(user_id=user.id, tg_user_id=i, session_enc=crypto.encrypt("S"), **kw)

    alice = acct(a, 1, first_name="Alice", is_premium=True)
    bob = acct(a, 2, username="bobby", status=AccountStatus.PAUSED)
    dead = acct(a, 3, first_name="Dead", status=AccountStatus.DEAD)
    mallory = acct(b, 4, first_name="Mallory")
    crypto_chat = Chat(
        tg_chat_id=-1001, type=ChatType.SUPERGROUP, title="Crypto Chat", username="cryptochat",
        slowmode_seconds=30, default_banned_rights={"send_media": True, "embed_links": True, "send_gifs": False},
        members_count=500,
    )  # fmt: skip
    quiet = Chat(tg_chat_id=-1002, type=ChatType.SUPERGROUP, title="Quiet")
    channel = Chat(tg_chat_id=-1003, type=ChatType.CHANNEL, title="News", linked_chat_id=-1004)
    foreign_chat = Chat(tg_chat_id=-1005, type=ChatType.SUPERGROUP, title="Foreign")
    post = Post(user_id=a.id, text="Hi")
    foreign_post = Post(user_id=b.id, text="Secret")
    db.add_all([alice, bob, dead, mallory, crypto_chat, quiet, channel, foreign_chat, post, foreign_post])
    await db.flush()

    def link(account, chat, **kw) -> AccountChat:
        return AccountChat(account_id=account.id, chat_id=chat.id, rights={"send_text": True}, **kw)

    db.add_all(
        [
            link(alice, crypto_chat, last_success_at=D1 + timedelta(hours=1)),
            link(
                bob, crypto_chat, write_forbidden_errors=2, consecutive_errors=3, last_error_at=D1 + timedelta(hours=5)
            ),  # fmt: skip
            link(alice, quiet, is_excluded=True, excluded_reason="noisy"),
            link(bob, quiet, is_member=False),
            AccountChat(account_id=alice.id, chat_id=channel.id),
            link(mallory, foreign_chat),
            link(mallory, crypto_chat),  # another user's account in the same chat is never counted
        ]
    )
    camp = Campaign(
        user_id=a.id, name="Spring", status=CampaignStatus.ACTIVE, schedule_type=ScheduleType.INTERVAL,
        interval_seconds=3600, next_run_at=D1 + timedelta(days=5), timezone="Europe/Kyiv",
        last_run_result={"skipped_total": 2},
    )  # fmt: skip
    draft = Campaign(user_id=a.id, name="Draft")
    foreign_camp = Campaign(user_id=b.id, name="Theirs")
    db.add_all([camp, draft, foreign_camp])
    await db.flush()

    def pub(account, chat, status, at, *, user=a, **kw) -> Publication:
        return Publication(
            user_id=user.id, account_id=account.id, chat_id=chat.id, post_id=(post if user is a else foreign_post).id,
            status=status, scheduled_at=at, **kw,
        )  # fmt: skip

    # Local days (Kyiv, UTC+2): the 10th = 22:00 UTC on the 9th .. 21:59 UTC on the 10th.
    day10 = datetime(2026, 3, 10, 9, tzinfo=UTC)
    day11 = datetime(2026, 3, 11, 9, tzinfo=UTC)
    pubs = [
        pub(alice, crypto_chat, S.SENT, day10, campaign_id=camp.id),
        pub(alice, crypto_chat, S.SENT, day10 + timedelta(hours=1), campaign_id=camp.id),
        pub(alice, crypto_chat, S.SENT, datetime(2026, 3, 10, 22, 30, tzinfo=UTC)),  # 00:30 on the 11th, local
        pub(
            bob,
            crypto_chat,
            S.FAILED,
            day11,
            error_code="CHAT_WRITE_FORBIDDEN",
            error_text="no rights",
            campaign_id=camp.id,
        ),  # fmt: skip
        pub(
            bob,
            crypto_chat,
            S.FAILED,
            day11 + timedelta(hours=1),
            error_code="CHAT_WRITE_FORBIDDEN",
            campaign_id=camp.id,
        ),  # fmt: skip
        pub(bob, quiet, S.RETRY, day11 + timedelta(hours=2), error_code="FLOOD_WAIT", campaign_id=camp.id),
        pub(alice, quiet, S.SKIPPED, day11, error_code="EXCLUDED", campaign_id=camp.id),
        pub(alice, channel, S.PENDING, datetime(2026, 3, 12, 9, tzinfo=UTC), campaign_id=camp.id),
        pub(dead, quiet, S.FAILED, datetime(2026, 3, 12, 10, tzinfo=UTC), error_code="SESSION_DEAD"),
        pub(alice, crypto_chat, S.FAILED, datetime(2026, 2, 1, tzinfo=UTC), error_code="TEXT_TOO_LONG"),  # old
        pub(mallory, foreign_chat, S.FAILED, day11, user=b, error_code="CHAT_WRITE_FORBIDDEN"),
    ]
    db.add_all(pubs)
    db.add_all(
        [
            AccountEvent(
                account_id=bob.id,
                type=AccountEventType.FLOOD_WAIT,
                data={"code": "FLOOD_WAIT", "seconds": 300},
                created_at=day11,
            ),  # fmt: skip
            AccountEvent(
                account_id=bob.id,
                type=AccountEventType.FLOOD_WAIT,
                data={"seconds": 600},
                created_at=day11 + timedelta(hours=3),
            ),  # fmt: skip
            AccountEvent(
                account_id=bob.id,
                type=AccountEventType.FLOOD_WAIT,
                data={"seconds": 99},
                created_at=datetime(2026, 2, 1, tzinfo=UTC),
            ),  # outside the period
            AccountEvent(
                account_id=alice.id,
                type=AccountEventType.PREMIUM_CHANGED,
                data={"is_premium": False},
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
            ),  # fmt: skip
            AccountEvent(
                account_id=alice.id,
                type=AccountEventType.PREMIUM_CHANGED,
                data={"is_premium": True},
                created_at=datetime(2026, 2, 1, tzinfo=UTC),
            ),  # fmt: skip
        ]
    )
    await db.commit()

    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type(
            "W",
            (),
            dict(c=client, a=a, b=b, alice=alice, bob=bob, dead=dead, mallory=mallory, chat=crypto_chat, quiet=quiet,
                 channel=channel, foreign_chat=foreign_chat, camp=camp, draft=draft, foreign_camp=foreign_camp, db=db),
        )  # fmt: skip


async def get(w, path, user=None, **params):
    return await w.c.get(f"/api/v1/analytics{path}", params={"date_from": FROM, "date_to": TO, **params},
                         headers=auth(user or w.a))  # fmt: skip


async def test_requires_login_and_validates_the_period(world):
    w = world
    assert (await w.c.get("/api/v1/analytics/overview")).status_code == 401
    r = await get(w, "/overview", date_from=TO, date_to=FROM)
    assert (r.status_code, r.json()["code"]) == (422, "INVALID_PERIOD")


async def test_overview_counts_the_period_and_series_by_local_day(world):
    w = world
    body = (await get(w, "/overview")).json()
    # 3 sent; 3 failed (2 bob, 1 dead) - the old failure and the other user's are outside; retry + pending are queued
    assert body["totals"] == {"sent": 3, "failed": 3, "skipped": 1, "queued": 2, "success_rate": 50.0}
    assert body["period"]["bucket"] == "day" and body["period"]["timezone"] == "Europe/Kyiv"
    assert [p["t"] for p in body["series"]] == ["2026-03-10", "2026-03-11", "2026-03-12"]
    # the send at 22:30 UTC belongs to the 11th for a user in Kyiv
    assert body["series"][0] == {"t": "2026-03-10", "sent": 2, "failed": 0, "skipped": 0}
    assert body["series"][1] == {"t": "2026-03-11", "sent": 1, "failed": 2, "skipped": 1}
    assert body["series"][2] == {"t": "2026-03-12", "sent": 0, "failed": 1, "skipped": 0}
    assert body["accounts"] == {"total": 3, "active": 1, "paused": 1, "dead": 1, "disconnected": 0,
                                "premium": 1, "regular": 2}  # fmt: skip
    assert body["campaigns"] == {"active": 1, "paused": 0, "draft": 1, "finished": 0}


async def test_overview_filters_by_premium_account_and_campaign(world):
    w = world
    premium = (await get(w, "/overview", premium="true")).json()
    assert premium["totals"] == {"sent": 3, "failed": 0, "skipped": 1, "queued": 1, "success_rate": 100.0}
    assert (premium["accounts"]["total"], premium["accounts"]["premium"], premium["accounts"]["regular"]) == (1, 1, 0)
    regular = (await get(w, "/overview", premium="false")).json()
    assert regular["totals"]["sent"] == 0 and regular["totals"]["failed"] == 3
    only_bob = (await get(w, "/overview", account_id=[w.bob.id])).json()
    assert only_bob["totals"]["failed"] == 2 and only_bob["totals"]["queued"] == 1
    by_campaign = (await get(w, "/overview", campaign_id=[w.camp.id])).json()
    assert by_campaign["totals"] == {"sent": 2, "failed": 2, "skipped": 1, "queued": 2, "success_rate": 50.0}


async def test_overview_by_hours_for_a_short_period(world):
    w = world
    body = (
        await get(w, "/overview", date_from="2026-03-10T00:00:00+02:00", date_to="2026-03-11T00:00:00+02:00")
    ).json()
    assert body["period"]["bucket"] == "hour" and len(body["series"]) == 24
    hours = {p["t"]: p["sent"] for p in body["series"]}
    assert hours["2026-03-10T11:00"] == 1 and hours["2026-03-10T12:00"] == 1  # 09:00 and 10:00 UTC
    assert sum(hours.values()) == 2


async def test_other_users_see_only_their_own_numbers(world):
    w = world
    body = (await get(w, "/overview", user=w.b)).json()
    assert body["totals"]["failed"] == 1 and body["totals"]["sent"] == 0
    assert body["accounts"]["total"] == 1
    assert (await get(w, f"/accounts/{w.alice.id}", user=w.b)).status_code == 404
    assert (await get(w, f"/campaigns/{w.camp.id}", user=w.b)).status_code == 404
    assert (await get(w, f"/chats/{w.chat.id}", user=w.b)).json()["accounts"] == 1  # only Mallory is in it for b


async def test_accounts_list_with_flood_chats_and_last_error(world):
    w = world
    body = (await get(w, "/accounts")).json()
    assert body["total"] == 3
    # problems first: dead, then paused, then active
    assert [r["name"] for r in body["items"]] == ["Dead", "@bobby", "Alice"]
    dead, bob, alice = body["items"]
    assert bob["status"] == "paused" and bob["totals"]["failed"] == 2 and bob["totals"]["success_rate"] == 0.0
    assert bob["flood"]["count"] == 2 and bob["flood"]["seconds"] == 900  # the February event is outside
    assert bob["flood"]["last_at"].startswith("2026-03-11T12:00")
    assert bob["chats"] == {"active": 1, "excluded": 0, "problem": 1, "left": 1}
    assert bob["last_error"]["code"] == "FLOOD_WAIT" and bob["last_error"]["chat_title"] == "Quiet"
    assert alice["is_premium"] is True and alice["totals"]["sent"] == 3
    assert alice["chats"] == {"active": 2, "excluded": 1, "problem": 0, "left": 0}
    assert alice["last_error"]["code"] == "TEXT_TOO_LONG"  # the latest error is looked for in all time
    assert dead["totals"]["failed"] == 1 and dead["flood"] == {"count": 0, "seconds": 0, "last_at": None}


async def test_accounts_list_filters_sorts_and_pages(world):
    w = world

    async def names(**params):
        return [r["name"] for r in (await get(w, "/accounts", **params)).json()["items"]]

    assert await names(premium="true") == ["Alice"]
    assert await names(status=["paused", "dead"]) == ["Dead", "@bobby"]
    assert await names(q="BOB") == ["@bobby"]
    assert await names(sort="name") == ["@bobby", "Alice", "Dead"]
    assert await names(sort="sent") == ["Alice", "@bobby", "Dead"]
    assert await names(sort="success_rate") == ["@bobby", "Dead", "Alice"]  # the worst first
    page = (await get(w, "/accounts", limit=1, offset=1)).json()
    assert (page["total"], [r["name"] for r in page["items"]]) == (3, ["@bobby"])


async def test_account_detail(world):
    w = world
    body = (await get(w, f"/accounts/{w.bob.id}")).json()
    assert body["name"] == "@bobby" and body["totals"]["failed"] == 2
    assert [p["failed"] for p in body["series"]] == [0, 2, 0]
    assert [(f["seconds"], f["code"]) for f in body["flood_events"]] == [(600, None), (300, "FLOOD_WAIT")]
    assert [(e["code"], e["category"], e["count"], e["chats"]) for e in body["errors"]] == [
        ("CHAT_WRITE_FORBIDDEN", "chat_forbidden", 2, 1),
        ("FLOOD_WAIT", "account_pause", 1, 1),
    ]
    chats = {c["title"]: c for c in body["chat_stats"]}
    assert body["chat_stats_total"] == 2
    crypto_row = chats["Crypto Chat"]
    assert crypto_row["is_problem"] is True and crypto_row["write_forbidden_errors"] == 2
    assert crypto_row["totals"]["failed"] == 2 and crypto_row["last_error"]["code"] == "CHAT_WRITE_FORBIDDEN"
    assert chats["Quiet"]["is_member"] is False
    assert body["chat_stats"][0]["title"] == "Crypto Chat"  # problems first

    alice = (await get(w, f"/accounts/{w.alice.id}")).json()
    assert [(h["is_premium"]) for h in alice["premium_history"]] == [True, False]  # newest first
    excluded = next(c for c in alice["chat_stats"] if c["title"] == "Quiet")
    assert excluded["is_excluded"] is True and excluded["excluded_reason"] == "noisy"
    channel = next(c for c in alice["chat_stats"] if c["title"] == "News")
    assert channel["can_write"] is None
    assert (await get(w, "/accounts/99999")).status_code == 404


async def test_chats_list(world):
    w = world
    body = (await get(w, "/chats")).json()
    # Foreign is not the user's; failures first (Quiet has 1 failed, Crypto 2)
    assert [c["title"] for c in body["items"]] == ["Crypto Chat", "Quiet", "News"]
    crypto_row = body["items"][0]
    assert crypto_row["restrictions"] == ["send_media", "embed_links"]  # send_gifs=False is not a restriction
    assert (crypto_row["accounts"], crypto_row["senders"], crypto_row["excluded"], crypto_row["blocked"]) == (
        2,
        1,
        0,
        1,
    )
    assert crypto_row["totals"] == {"sent": 3, "failed": 2, "skipped": 0, "queued": 0, "success_rate": 60.0}
    assert crypto_row["slowmode_seconds"] == 30 and crypto_row["members_count"] == 500
    assert crypto_row["last_success_at"].startswith("2026-03-10T01:00")
    assert crypto_row["last_error"]["code"] == "CHAT_WRITE_FORBIDDEN"  # newer than the February TEXT_TOO_LONG
    quiet = body["items"][1]  # only alice is a member (bob left); excluded for her
    assert (quiet["accounts"], quiet["excluded"]) == (1, 1)
    assert quiet["totals"]["queued"] == 1 and quiet["totals"]["skipped"] == 1


async def test_chats_list_filters(world):
    w = world

    async def titles(**params):
        return [c["title"] for c in (await get(w, "/chats", **params)).json()["items"]]

    assert await titles(q="cryp") == ["Crypto Chat"]
    assert await titles(type=["channel"]) == ["News"]
    assert await titles(account_id=[w.bob.id]) == ["Crypto Chat"]  # bob's only membership
    assert await titles(premium="false") == ["Crypto Chat"]
    assert await titles(sort="title") == ["Crypto Chat", "News", "Quiet"]
    assert await titles(sort="sent") == ["Crypto Chat", "News", "Quiet"]
    page = (await get(w, "/chats", limit=1, offset=2)).json()
    assert (page["total"], [c["title"] for c in page["items"]]) == (3, ["News"])


async def test_chat_detail(world):
    w = world
    body = (await get(w, f"/chats/{w.chat.id}")).json()
    assert body["title"] == "Crypto Chat" and body["accounts"] == 2
    assert [a["account_name"] for a in body["account_stats"]] == ["@bobby", "Alice"]  # the problem one first
    bob = body["account_stats"][0]
    assert bob["is_problem"] is True and bob["totals"]["failed"] == 2 and bob["write_forbidden_errors"] == 2
    assert [e["code"] for e in body["errors"]] == ["CHAT_WRITE_FORBIDDEN"]
    assert [p["sent"] for p in body["series"]] == [2, 1, 0]
    assert (await get(w, f"/chats/{w.foreign_chat.id}")).status_code == 404  # none of this user's accounts is in it
    assert (await get(w, "/chats/99999")).status_code == 404


async def test_campaigns_list_and_detail(world):
    w = world
    body = (await get(w, "/campaigns")).json()
    assert [c["name"] for c in body["items"]] == ["Draft", "Spring"]
    spring = body["items"][1]
    assert spring["totals"] == {"sent": 2, "failed": 2, "skipped": 1, "queued": 2, "success_rate": 50.0}
    assert (await get(w, "/campaigns", status=["active"])).json()["total"] == 1

    detail = (await get(w, f"/campaigns/{w.camp.id}")).json()
    assert detail["progress"] == {"planned": 7, "sent": 2, "failed": 2, "skipped": 1, "queued": 2, "percent_done": 71.4}
    assert detail["skipped_last_run"] == 2
    by_chat = {c["title"]: c["totals"] for c in detail["by_chat"]}
    assert by_chat["Crypto Chat"] == {"sent": 2, "failed": 2, "skipped": 0, "queued": 0, "success_rate": 50.0}
    assert detail["by_chat"][0]["title"] == "Crypto Chat"  # most failed first
    assert {a["account_name"]: a["totals"]["failed"] for a in detail["by_account"]} == {"Alice": 0, "@bobby": 2}
    assert [e["code"] for e in detail["errors"]] == ["CHAT_WRITE_FORBIDDEN", "FLOOD_WAIT"]
    runs = detail["next_runs"]
    assert len(runs) == 5 and runs[0].startswith("2026-03-15T00:00")
    assert runs[1].startswith("2026-03-15T01:00")  # hourly interval
    assert (await get(w, f"/campaigns/{w.draft.id}")).json()["next_runs"] == []
    assert (await get(w, f"/campaigns/{w.draft.id}")).json()["progress"]["percent_done"] is None


async def test_campaign_next_runs_for_cron_once_and_inactive(world):
    w = world
    camp = w.camp
    camp.schedule_type, camp.cron = ScheduleType.CRON, "0 9 * * *"
    await w.db.commit()
    runs = (await get(w, f"/campaigns/{camp.id}")).json()["next_runs"]
    assert [r[11:16] for r in runs] == ["00:00"] + ["07:00"] * 4  # the planner's own next run, then 09:00 Kyiv
    camp.schedule_type = ScheduleType.ONCE
    await w.db.commit()
    assert len((await get(w, f"/campaigns/{camp.id}")).json()["next_runs"]) == 1
    camp.status = CampaignStatus.PAUSED
    await w.db.commit()
    assert (await get(w, f"/campaigns/{camp.id}")).json()["next_runs"] == []


async def test_error_summary(world):
    w = world
    body = (await get(w, "/errors")).json()
    assert body["total"] == 4
    assert [(g["code"], g["count"], g["accounts"], g["chats"]) for g in body["groups"]] == [
        ("CHAT_WRITE_FORBIDDEN", 2, 1, 1),
        ("FLOOD_WAIT", 1, 1, 1),
        ("SESSION_DEAD", 1, 1, 1),
    ]
    assert [g["category"] for g in body["groups"]] == ["chat_forbidden", "account_pause", "account_dead"]
    skipped = (await get(w, "/errors", status=["skipped"])).json()
    assert [(g["code"], g["category"]) for g in skipped["groups"]] == [("EXCLUDED", None)]
    assert (await get(w, "/errors", chat_id=w.quiet.id)).json()["total"] == 2
    assert [g["code"] for g in (await get(w, "/errors", code="FLOOD_WAIT")).json()["groups"]] == ["FLOOD_WAIT"]
    assert (await get(w, "/errors", premium="true")).json()["total"] == 0
    assert (await get(w, "/errors", campaign_id=[w.camp.id])).json()["total"] == 3
