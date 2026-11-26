"""Activity and limits analytics (ADR-050): what an account did before Telegram limited it."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.core import crypto
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import AccountEvent, Chat, Post, Publication, TgAccount, User
from app.models.enums import AccountEventType, ChatType, PublicationStatus
from app.services.analytics import limits
from app.services.analytics.period import resolve_period

T0 = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)


def event(kind, at, id_=1, **data) -> AccountEvent:
    return AccountEvent(id=id_, account_id=1, type=kind, data=data, created_at=at)


def test_flood_codes_spam_answers_and_a_dead_session_are_incidents_and_other_events_are_not():
    events = [
        event(AccountEventType.FLOOD_WAIT, T0, 1, code="FLOOD_WAIT", seconds=300),
        event(AccountEventType.FLOOD_WAIT, T0 + timedelta(hours=2), 2, code="PEER_FLOOD", seconds=86400),
        event(AccountEventType.SPAM_CHECK, T0 + timedelta(hours=3), 3, status="limited", trigger="peer_flood"),
        event(AccountEventType.SPAM_CHECK, T0 + timedelta(hours=4), 4, status="free"),  # not an incident
        event(AccountEventType.STATUS_CHANGED, T0 + timedelta(hours=5), 5, old="active", new="paused"),
        event(AccountEventType.STATUS_CHANGED, T0 + timedelta(hours=6), 6, old="active", new="dead"),
        event(AccountEventType.CONNECTED, T0 + timedelta(hours=7), 7),
    ]
    found = limits.incidents_from_events(events)
    assert [i.kind for i in found] == ["flood_wait", "peer_flood", "spam_limited", "dead"]
    assert found[0].seconds == 300 and found[2].during == "peer_flood"


def test_the_same_incident_again_within_half_an_hour_is_a_repeat_not_a_new_one():
    events = [
        event(AccountEventType.FLOOD_WAIT, T0 + timedelta(minutes=m), m, code="FLOOD_WAIT", seconds=60)
        for m in (0, 5, 20, 90)
    ]
    found = limits.incidents_from_events(events)
    assert [(i.at, i.repeats) for i in found] == [(T0, 2), (T0 + timedelta(minutes=90), 0)]
    # another kind close by stays separate
    both = limits.incidents_from_events(
        [
            event(AccountEventType.FLOOD_WAIT, T0, 1, code="FLOOD_WAIT"),
            event(AccountEventType.FLOOD_WAIT, T0, 2, code="PEER_FLOOD"),
        ]
    )
    assert [i.kind for i in both] == ["flood_wait", "peer_flood"]


def test_the_timeline_counts_a_window_and_the_run_before_an_incident():
    tl = limits.Timeline()
    for minutes in (0, 10, 20, 30):  # a run of four, then a pause of two hours, then a run of three
        tl.add("message", T0 + timedelta(minutes=minutes))
    for minutes in (150, 160, 170):
        tl.add("message", T0 + timedelta(minutes=minutes))
    tl.add("join", T0 + timedelta(minutes=175))
    tl.sort()
    end = T0 + timedelta(minutes=180)
    assert tl.count("message", end - timedelta(hours=1), end) == 3
    assert tl.amounts(end, timedelta(hours=24))["message"] == 7
    assert tl.amounts(end, timedelta(hours=24))["join"] == 1
    assert tl.run(end) == (4, 30)  # three messages and a join since the pause; the first of them 30 minutes ago
    assert limits.Timeline().run(end) == (0, 0)


def test_spread_of_few_and_many_values():
    assert limits.spread([]) is None
    one = limits.spread([7])
    assert (one.min, one.median, one.max) == (7, 7, 7)
    many = limits.spread(list(range(1, 101)))
    assert (many.min, many.p25, many.median, many.p75, many.max) == (1, 26, 50, 75, 100)


# ---- API ----


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db):
    user = User(email="a@x.io", timezone="UTC")
    other = User(email="b@x.io")
    db.add_all([user, other])
    await db.flush()
    alice = TgAccount(user_id=user.id, tg_user_id=1, session_enc=crypto.encrypt("S"), first_name="Alice")
    mallory = TgAccount(user_id=other.id, tg_user_id=2, session_enc=crypto.encrypt("S"))
    group = Chat(tg_chat_id=-1001, type=ChatType.SUPERGROUP, title="G")
    channel = Chat(tg_chat_id=-1002, type=ChatType.CHANNEL, title="C", linked_chat_id=-1003)
    post = Post(user_id=user.id, text="Hi")
    db.add_all([alice, mallory, group, channel, post])
    await db.flush()

    def pub(chat, at, status=PublicationStatus.SENT):
        return Publication(
            user_id=user.id, account_id=alice.id, chat_id=chat.id, post_id=post.id, status=status,
            scheduled_at=at, sent_at=at,
        )  # fmt: skip

    day = datetime(2026, 3, 10, 0, 0, tzinfo=UTC)
    for i in range(6):  # six posts and two comments in the morning, a failed one that must not count
        db.add(pub(group, day + timedelta(hours=8, minutes=i * 5)))
    db.add_all([pub(channel, day + timedelta(hours=8, minutes=40)), pub(channel, day + timedelta(hours=8, minutes=45))])
    db.add(pub(group, day + timedelta(hours=8, minutes=50), PublicationStatus.FAILED))
    db.add(AccountEvent(account_id=alice.id, type=AccountEventType.FLOOD_WAIT, created_at=day + timedelta(hours=9),
                        data={"code": "PEER_FLOOD", "seconds": 86400}))  # fmt: skip
    left_at = day + timedelta(hours=8, minutes=1)
    db.add(AccountEvent(account_id=alice.id, type=AccountEventType.CHAT_LEFT, created_at=left_at, data={"title": "x"}))
    await db.commit()
    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="https://t") as client:
        yield type("W", (), dict(c=client, user=user, other=other, alice=alice, mallory=mallory))


PERIOD = {"date_from": "2026-03-09T00:00:00+00:00", "date_to": "2026-03-12T00:00:00+00:00"}


async def test_the_account_page_shows_actions_by_kind_and_what_came_before_the_incident(world):
    w = world
    r = await w.c.get(f"/api/v1/analytics/accounts/{w.alice.id}/activity", params=PERIOD, headers=auth(w.user))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["totals"] == {"message": 6, "comment": 2, "direct": 0, "join": 0, "leave": 1, "dialog": 0, "reply": 0}
    morning = next(p for p in body["series"] if p["t"] == "2026-03-10")
    assert (morning["message"], morning["comment"], morning["leave"]) == (6, 2, 1)
    [incident] = body["incidents"]
    assert incident["kind"] == "peer_flood" and incident["seconds"] == 86400
    assert incident["before_1h"]["message"] == 6 and incident["before_24h"]["comment"] == 2
    assert incident["run_actions"] == 8 and incident["hours_since_previous"] is None
    assert body["markers"] == [{"t": "2026-03-10", "kind": "peer_flood"}]


async def test_another_users_account_is_not_found(world):
    w = world
    r = await w.c.get(f"/api/v1/analytics/accounts/{w.mallory.id}/activity", params=PERIOD, headers=auth(w.user))
    assert r.status_code == 404
    assert (await w.c.get(f"/api/v1/analytics/accounts/{w.alice.id}/activity", params=PERIOD)).status_code == 401


async def test_the_limits_view_gathers_the_amounts_before_incidents_and_compares_days(world):
    w = world
    r = await w.c.get("/api/v1/analytics/limits", params=PERIOD, headers=auth(w.user))
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["accounts"], body["incidents"]) == (1, 1)
    [kind] = body["kinds"]
    assert kind["kind"] == "peer_flood" and kind["accounts"] == 1
    assert kind["before_24h"]["message"]["median"] == 6
    messages = next(d for d in body["days"] if d["action"] == "message")
    assert messages["trouble"]["days"] == 1 and messages["trouble"]["spread"]["max"] == 6
    assert messages["ok"]["days"] == 0 and messages["ok"]["spread"] is None
    assert resolve_period(None, None, "UTC").bucket == "day"  # the default period still resolves


def test_every_endpoint_has_its_own_operation_id():
    """The generated TypeScript types are keyed by operation id: a repeated one silently swaps the types of two
    endpoints (a `get_limits` in two routers once did)."""
    seen: dict[str, str] = {}
    for path, methods in create_app().openapi()["paths"].items():
        for method, operation in methods.items():
            operation_id = operation["operationId"]
            assert operation_id not in seen, f"{operation_id}: {seen[operation_id]} and {method} {path}"
            seen[operation_id] = f"{method} {path}"
