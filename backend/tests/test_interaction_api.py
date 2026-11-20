from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.api.deps import get_throttle
from app.core import crypto
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import AiUsage, InteractionGroup, InteractionMessage, InteractionPair, TgAccount, User
from app.models.enums import AccountStatus, InteractionMemberStatus, InteractionPairStatus
from app.services.ai.generator import Usage
from app.services.auth import Throttle
from app.services.interaction import service

from tests.test_auth import FakeCounter  # isort: skip


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db, monkeypatch):
    a, b = User(email="a@x.io", timezone="Europe/Kyiv"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()

    def acct(user, i, **kw) -> TgAccount:
        kw.setdefault("status", AccountStatus.ACTIVE)
        return TgAccount(user_id=user.id, tg_user_id=i, session_enc=crypto.encrypt("S"), **kw)

    a1 = acct(a, 1, first_name="Alice", username="alice", device={"lang_code": "uk-UA"})
    a2 = acct(a, 2, first_name="Bob")
    a3 = acct(a, 3, first_name="Carol")
    dead = acct(a, 4, first_name="Dead", status=AccountStatus.DEAD)
    b1 = acct(b, 5, first_name="Mallory")
    db.add_all([a1, a2, a3, dead, b1])
    await db.commit()

    app = create_app()
    counter = FakeCounter()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_throttle] = lambda: Throttle(counter)
    seen: list[dict] = []

    async def fake_persona(*, name, language, hint, client=None):
        seen.append({"name": name, "language": language, "hint": hint})
        persona = {"language": language or "en", "style": "calm", "interests": ["books"],
                   "message_length": "short", "emoji": "rarely", "quirks": ""}  # fmt: skip
        return persona, Usage(input_tokens=10, output_tokens=5), "claude-haiku-5-5"

    monkeypatch.setattr(service, "generate_persona", fake_persona)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type("W", (), dict(c=client, a=a, b=b, a1=a1, a2=a2, a3=a3, dead=dead, b1=b1, db=db, seen=seen,
                                 counter=counter))  # fmt: skip


async def create(w, user=None, **body):
    body.setdefault("name", "Friends")
    if "account_ids" not in body:
        body["account_ids"] = [w.a1.id, w.a2.id]
    return await w.c.post("/api/v1/interaction/groups", json=body, headers=auth(user or w.a))


# --- groups ---


async def test_create_uses_the_users_time_zone_and_starts_paused(world):
    w = world
    r = await create(w, intensity="high", language="uk")
    assert r.status_code == 201, r.text
    g = r.json()
    assert (g["status"], g["intensity"], g["timezone"], g["language"]) == ("paused", "high", "Europe/Kyiv", "uk")
    assert (g["active_from_hour"], g["active_to_hour"]) == (9, 23)
    assert (g["members_total"], g["members_active"], g["pair_actions"]) == (2, 2, True)
    assert [m["account_name"] for m in g["members"]] == ["@alice · Alice", "Bob"]
    assert all(m["status"] == "active" and m["next_action_at"] is None for m in g["members"])


async def test_create_validates_input(world):
    w = world
    r = await create(w, account_ids=[w.a1.id, w.b1.id])
    assert (r.status_code, r.json()["code"]) == (404, "NOT_FOUND")  # another user's account
    r = await create(w, timezone="Mars/Base")
    assert (r.status_code, r.json()["code"], r.json()["params"]) == (422, "INVALID_TIMEZONE", {"timezone": "Mars/Base"})
    r = await create(w, language="not a language")
    assert (r.status_code, r.json()["code"]) == (422, "INVALID_LANGUAGE")
    r = await create(w, active_from_hour=24)
    assert (r.status_code, r.json()["code"]) == (422, "VALIDATION_ERROR")
    r = await create(w, ends_at="2030-01-01T10:00:00")  # no time zone
    assert (r.status_code, r.json()["code"]) == (422, "NAIVE_DATETIME")
    await w.db.rollback()
    assert (await w.db.scalar(select(InteractionGroup))) is None


async def test_update_changes_only_the_sent_fields(world):
    w = world
    gid = (await create(w, language="uk", ends_at="2030-01-01T10:00:00+00:00")).json()["id"]
    url = f"/api/v1/interaction/groups/{gid}"
    g = (
        await w.c.patch(url, json={"intensity": "low", "active_from_hour": 8, "active_to_hour": 8}, headers=auth(w.a))
    ).json()
    assert (g["intensity"], g["active_from_hour"], g["active_to_hour"], g["language"]) == ("low", 8, 8, "uk")
    assert g["working_now"] is True  # equal hours = around the clock
    g = (await w.c.patch(url, json={"language": None, "ends_at": None, "name": "Team"}, headers=auth(w.a))).json()
    assert (g["language"], g["ends_at"], g["name"]) == (
        None,
        None,
        "Team",
    )  # sent null = "each account its own", "until stopped"
    r = await w.c.patch(url, json={"name": ""}, headers=auth(w.a))
    assert r.status_code == 422


async def test_start_pause_stop_and_the_checks_before_start(world):
    w = world
    g = (await create(w)).json()
    base = f"/api/v1/interaction/groups/{g['id']}"
    started = (await w.c.post(f"{base}/start", headers=auth(w.a))).json()
    assert started["status"] == "active" and started["started_at"]
    assert all(m["next_action_at"] for m in started["members"])  # spread over the ramp-up
    assert (await w.c.post(f"{base}/pause", headers=auth(w.a))).json()["status"] == "paused"

    pair = InteractionPair(
        group_id=g["id"], account_a_id=w.a1.id, account_b_id=w.a2.id, topic="coffee", messages_count=2
    )
    w.db.add(pair)
    await w.db.commit()
    stopped = (await w.c.post(f"{base}/stop", headers=auth(w.a))).json()
    assert (stopped["closed_dialogs"], stopped["group"]["status"]) == (1, "stopped")
    assert all(m["next_action_at"] is None for m in stopped["group"]["members"])

    past = await w.c.patch(
        base, json={"ends_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat()}, headers=auth(w.a)
    )
    assert past.status_code == 200  # saving a past end is allowed; starting is not
    r = await w.c.post(f"{base}/start", headers=auth(w.a))
    assert (r.status_code, r.json()["code"]) == (422, "ENDS_AT_IN_PAST")

    empty = (await create(w, name="Solo", account_ids=[w.a3.id])).json()
    await w.c.delete(f"/api/v1/interaction/groups/{empty['id']}/members/{w.a3.id}", headers=auth(w.a))
    r = await w.c.post(f"/api/v1/interaction/groups/{empty['id']}/start", headers=auth(w.a))
    assert (r.status_code, r.json()["code"]) == (409, "GROUP_EMPTY")


async def test_delete_needs_a_stopped_group(world):
    w = world
    g = (await create(w)).json()
    base = f"/api/v1/interaction/groups/{g['id']}"
    await w.c.post(f"{base}/start", headers=auth(w.a))
    r = await w.c.delete(base, headers=auth(w.a))
    assert (r.status_code, r.json()["code"]) == (409, "GROUP_ACTIVE")
    await w.c.post(f"{base}/pause", headers=auth(w.a))
    assert (await w.c.delete(base, headers=auth(w.a))).status_code == 204
    assert (await w.c.get(base, headers=auth(w.a))).status_code == 404


async def test_list_counts_who_takes_part_and_whether_pairs_are_possible(world):
    w = world
    await create(w, name="One", account_ids=[w.a1.id])
    two = (await create(w, name="Two", account_ids=[w.a1.id, w.a2.id, w.dead.id])).json()
    assert (two["members_total"], two["members_active"], two["pair_actions"]) == (3, 2, True)  # the dead one is out
    listing = (await w.c.get("/api/v1/interaction/groups", headers=auth(w.a))).json()
    assert [g["name"] for g in listing["items"]] == ["Two", "One"]
    one = listing["items"][1]
    assert (one["members_active"], one["pair_actions"]) == (1, False)  # a single account: no dialogs
    only_paused = (await w.c.get("/api/v1/interaction/groups?status=active", headers=auth(w.a))).json()
    assert only_paused["items"] == []
    assert (await w.c.get("/api/v1/interaction/groups", headers=auth(w.b))).json()["items"] == []


async def test_other_users_cannot_touch_a_group(world):
    w = world
    gid = (await create(w)).json()["id"]
    base = f"/api/v1/interaction/groups/{gid}"
    for method, path, body in (("get", "", None), ("patch", "", {"name": "x"}), ("delete", "", None),
                               ("post", "/start", None), ("post", "/pause", None), ("post", "/stop", None),
                               ("post", "/members", {"account_ids": [w.b1.id]}),
                               ("delete", f"/members/{w.a1.id}", None), ("get", "/dialogs", None)):  # fmt: skip
        r = await w.c.request(method, base + path, json=body, headers=auth(w.b))
        assert (r.status_code, r.json()["code"]) == (404, "NOT_FOUND"), (method, path)


# --- members ---


async def test_add_and_remove_members(world):
    w = world
    gid = (await create(w)).json()["id"]
    base = f"/api/v1/interaction/groups/{gid}"
    g = (await w.c.post(f"{base}/members", json={"account_ids": [w.a3.id, w.a1.id]}, headers=auth(w.a))).json()
    assert [m["account_name"] for m in g["members"]] == ["@alice · Alice", "Bob", "Carol"]
    r = await w.c.post(f"{base}/members", json={"account_ids": [w.b1.id]}, headers=auth(w.a))
    assert (r.status_code, r.json()["code"]) == (404, "NOT_FOUND")

    pair = InteractionPair(group_id=gid, account_a_id=w.a1.id, account_b_id=w.a3.id, messages_count=1)
    w.db.add(pair)
    await w.db.commit()
    g = (await w.c.delete(f"{base}/members/{w.a3.id}", headers=auth(w.a))).json()
    assert [m["account_name"] for m in g["members"]] == ["@alice · Alice", "Bob"]
    assert (await w.db.get(InteractionPair, pair.id)).status == InteractionPairStatus.CLOSED
    r = await w.c.delete(f"{base}/members/{w.a3.id}", headers=auth(w.a))
    assert (r.status_code, r.json()["code"]) == (404, "NOT_FOUND")


async def test_member_rows_show_why_someone_is_not_taking_part(world):
    w = world
    gid = (await create(w, account_ids=[w.a1.id, w.a2.id, w.a3.id])).json()["id"]
    group = await w.db.get(InteractionGroup, gid)
    await w.db.refresh(group, ["members"])
    soon = datetime.now(UTC) + timedelta(minutes=30)
    by_account = {m.account_id: m for m in group.members}
    by_account[w.a2.id].paused_until = soon
    by_account[w.a3.id].status, by_account[w.a3.id].left_reason = InteractionMemberStatus.LEFT, "ACCOUNT_DEAD"
    pair = InteractionPair(group_id=gid, account_a_id=w.a1.id, account_b_id=w.a2.id, messages_count=1)
    w.db.add(pair)
    await w.db.flush()
    w.db.add(
        InteractionMessage(
            group_id=gid, pair_id=pair.id, sender_account_id=w.a1.id, receiver_account_id=w.a2.id, text="hi"
        )
    )
    await w.db.commit()
    g = (await w.c.get(f"/api/v1/interaction/groups/{gid}", headers=auth(w.a))).json()
    rows = {m["account_name"]: m for m in g["members"]}
    assert rows["Bob"]["paused_until"] and rows["Carol"]["left_reason"] == "ACCOUNT_DEAD"
    assert (g["members_total"], g["members_active"], g["pair_actions"]) == (3, 1, False)
    assert (rows["@alice · Alice"]["sent_24h"], rows["@alice · Alice"]["active_dialogs"]) == (1, 1)


# --- personas ---


async def test_persona_is_generated_edited_and_private(world):
    w = world
    r = await w.c.get(f"/api/v1/interaction/personas/{w.a1.id}", headers=auth(w.a))
    assert r.json() == {
        "account_id": w.a1.id,
        "account_name": "@alice · Alice",
        "persona": None,
        "default_language": "uk",
    }

    r = await w.c.post(
        f"/api/v1/interaction/personas/{w.a1.id}/generate", json={"hint": " a calm book lover "}, headers=auth(w.a)
    )
    assert r.status_code == 200, r.text
    assert w.seen == [{"name": "Alice", "language": "uk", "hint": "a calm book lover"}]
    assert r.json()["persona"]["style"] == "calm"
    usage = await w.db.scalar(select(AiUsage).where(AiUsage.user_id == w.a.id))
    assert usage.kind == "persona"

    r = await w.c.patch(
        f"/api/v1/interaction/personas/{w.a1.id}",
        json={"style": "very lively", "interests": ["chess", "tea"], "emoji": "often"},
        headers=auth(w.a),
    )
    p = r.json()["persona"]
    assert (p["style"], p["interests"], p["emoji"], p["message_length"]) == (
        "very lively",
        ["chess", "tea"],
        "often",
        "short",
    )

    r = await w.c.patch(f"/api/v1/interaction/personas/{w.a1.id}", json={"language": None}, headers=auth(w.a))
    assert (r.status_code, r.json()["code"], r.json()["params"]) == (422, "INVALID_PERSONA", {"field": "language"})
    r = await w.c.patch(f"/api/v1/interaction/personas/{w.a1.id}", json={"emoji": "lots"}, headers=auth(w.a))
    assert r.status_code == 422  # not one of never / rarely / often

    for method, path in (("get", ""), ("patch", ""), ("post", "/generate")):
        r = await w.c.request(method, f"/api/v1/interaction/personas/{w.a1.id}{path}", json={}, headers=auth(w.b))
        assert r.status_code == 404, (method, path)


async def test_persona_generation_is_rate_limited(world):
    w = world
    w.counter.data[f"throttle:ai:{w.a.id}"] = 60
    r = await w.c.post(f"/api/v1/interaction/personas/{w.a1.id}/generate", json={}, headers=auth(w.a))
    assert r.status_code == 429 and w.seen == []


# --- journal ---


async def test_dialogs_and_their_lines(world):
    w = world
    gid = (await create(w)).json()["id"]
    now = datetime.now(UTC)
    old = InteractionPair(
        group_id=gid, account_a_id=w.a1.id, account_b_id=w.a2.id, topic="coffee", language="uk",
        status=InteractionPairStatus.CLOSED, messages_count=2, last_message_at=now - timedelta(hours=5),
    )  # fmt: skip
    fresh = InteractionPair(group_id=gid, account_a_id=w.a1.id, account_b_id=w.a3.id, topic="weather",
                            messages_count=1, last_message_at=now)  # fmt: skip
    silent = InteractionPair(group_id=gid, account_a_id=w.a2.id, account_b_id=w.a3.id, messages_count=0)
    w.db.add_all([old, fresh, silent])
    await w.db.flush()
    for i, (pair, sender, text) in enumerate(
        [(old, w.a1, "Hi!"), (old, w.a2, "Hello, how are you?"), (fresh, w.a3, "Rain again")]
    ):
        w.db.add(InteractionMessage(group_id=gid, pair_id=pair.id, sender_account_id=sender.id,
                                    receiver_account_id=w.a2.id, text=text, ai_tokens=20 + i,
                                    created_at=now - timedelta(minutes=10 - i)))  # fmt: skip
    await w.db.commit()

    listing = (await w.c.get(f"/api/v1/interaction/groups/{gid}/dialogs", headers=auth(w.a))).json()
    assert [d["topic"] for d in listing["items"]] == ["weather", "coffee"]  # the freshest first; silent ones hidden
    assert listing["items"][0]["account_b_name"] == "Carol"
    everything = (
        await w.c.get(f"/api/v1/interaction/groups/{gid}/dialogs?with_messages=false", headers=auth(w.a))
    ).json()
    assert everything["total"] == 3
    closed = (await w.c.get(f"/api/v1/interaction/groups/{gid}/dialogs?status=closed", headers=auth(w.a))).json()
    assert [d["topic"] for d in closed["items"]] == ["coffee"]
    bobs = (await w.c.get(f"/api/v1/interaction/groups/{gid}/dialogs?account_id={w.a3.id}", headers=auth(w.a))).json()
    assert [d["topic"] for d in bobs["items"]] == ["weather"]

    r = (await w.c.get(f"/api/v1/interaction/dialogs/{old.id}", headers=auth(w.a))).json()
    assert [(m["sender_name"], m["text"]) for m in r["messages"]] == [
        ("@alice · Alice", "Hi!"),
        ("Bob", "Hello, how are you?"),
    ]
    assert r["dialog"]["language"] == "uk" and r["messages"][0]["ai_tokens"] == 20
    assert (await w.c.get(f"/api/v1/interaction/dialogs/{old.id}", headers=auth(w.b))).status_code == 404
    assert (await w.c.get("/api/v1/interaction/dialogs/99999", headers=auth(w.a))).status_code == 404


async def test_browsing_settings_and_what_the_ai_picked(world):
    """ADR-037: browsing is on by default (as before); scope and like chance can be set; members show how many own
    chats the AI picked (null = not yet, 0 = nothing fits the interests)."""
    w = world
    g = (await create(w)).json()
    assert (g["browse_enabled"], g["browse_scope"], g["browse_reaction_chance"]) == (True, "both", None)
    assert g["browse_reaction_default"] == 10  # medium intensity
    url = f"/api/v1/interaction/groups/{g['id']}"
    r = await w.c.patch(url, json={"browse_scope": "channels", "browse_reaction_chance": 25}, headers=auth(w.a))
    assert (r.json()["browse_scope"], r.json()["browse_reaction_chance"], r.json()["browse_enabled"]) == (
        "channels",
        25,
        True,
    )
    r = await w.c.patch(url, json={"browse_enabled": False, "browse_reaction_chance": None}, headers=auth(w.a))
    assert (r.json()["browse_enabled"], r.json()["browse_reaction_chance"], r.json()["browse_scope"]) == (
        False,
        None,
        "channels",
    )
    bad = await w.c.patch(url, json={"browse_scope": "selected"}, headers=auth(w.a))
    assert bad.status_code == 422  # only channels / groups / both

    w.a1.browse_picks = {"basis": "x", "chat_ids": [], "topics": ["football"], "at": "2026-11-10T00:00:00+00:00"}
    await w.db.commit()
    members = {m["account_id"]: m for m in (await w.c.get(url, headers=auth(w.a))).json()["members"]}
    assert (members[w.a1.id]["browse_chats"], members[w.a1.id]["browse_topics"]) == (0, ["football"])
    assert members[w.a2.id]["browse_chats"] is None
    assert (members[w.a1.id]["sent_24h"], members[w.a1.id]["dialogs_started_24h"]) == (0, 0)
    detail = (await w.c.get(url, headers=auth(w.a))).json()
    assert (detail["max_messages_per_day"], detail["max_new_dialogs_per_day"]) == (30, 5)
