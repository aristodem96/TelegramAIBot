from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.api.deps import get_throttle
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import (
    AccountChat,
    AccountFolder,
    AiTemplate,
    Campaign,
    Chat,
    Post,
    Publication,
    TgAccount,
    User,
)
from app.models.enums import (
    CampaignAiMode,
    CampaignStatus,
    ChatType,
    PostReview,
    PostSource,
    PublicationStatus,
)
from app.services.auth import Throttle
from app.services.posting import ai_campaign, planner

from tests.test_ai_generator import fake_client  # isort: skip
from tests.test_auth import FakeCounter  # isort: skip


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db):
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()
    a1 = TgAccount(user_id=a.id, tg_user_id=1, session_enc="x", first_name="Alice")
    a2 = TgAccount(user_id=a.id, tg_user_id=2, session_enc="x", username="bob")
    b1 = TgAccount(user_id=b.id, tg_user_id=3, session_enc="x")
    g1 = Chat(tg_chat_id=-1001, type=ChatType.SUPERGROUP, title="Alpha chat", username="alpha")
    g2 = Chat(tg_chat_id=-1002, type=ChatType.SUPERGROUP, title="Beta chat")
    g3 = Chat(tg_chat_id=-1003, type=ChatType.SUPERGROUP, title="Muted chat")
    news = Chat(tg_chat_id=-1004, type=ChatType.CHANNEL, title="News", linked_chat_id=-1001)
    plain = Chat(tg_chat_id=-1005, type=ChatType.CHANNEL, title="Read only")
    gb = Chat(tg_chat_id=-1006, type=ChatType.SUPERGROUP, title="Mallory chat")
    p1, p2 = Post(user_id=a.id, text="one", title="First"), Post(user_id=a.id, text="two")
    pb = Post(user_id=b.id, text="foreign")
    tpl = AiTemplate(user_id=a.id, name="Cafe", task="write about the cafe", variants=2)
    db.add_all([a1, a2, b1, g1, g2, g3, news, plain, gb, p1, p2, pb, tpl])
    await db.flush()
    ok = {"send_text": True}
    db.add_all(
        [
            AccountChat(account_id=a1.id, chat_id=g1.id, rights=ok),
            AccountChat(account_id=a2.id, chat_id=g1.id, rights=ok),
            AccountChat(account_id=a1.id, chat_id=g2.id, rights=ok),
            AccountChat(account_id=a1.id, chat_id=g3.id, rights={"send_text": False}),  # cannot write there
            AccountChat(account_id=a1.id, chat_id=news.id, rights={}),
            AccountChat(account_id=a1.id, chat_id=plain.id, rights={}),
            AccountChat(account_id=b1.id, chat_id=gb.id, rights=ok),
        ]
    )
    db.add(AccountFolder(account_id=a1.id, tg_filter_id=2, title="Work", chat_ids=[g1.id, news.id]))
    await db.commit()

    app = create_app()
    counter = FakeCounter()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_throttle] = lambda: Throttle(counter)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type(
            "W",
            (),
            dict(c=client, a=a, b=b, a1=a1, a2=a2, b1=b1, g1=g1, g2=g2, g3=g3, news=news, plain=plain, gb=gb,
                 p1=p1, p2=p2, pb=pb, tpl=tpl, db=db),
        )  # fmt: skip


def ai_post(w, campaign_id, text, review):
    return Post(user_id=w.a.id, campaign_id=campaign_id, text=text, review_status=review, source=PostSource.AI)


def ready_body(w, **extra):
    return {
        "name": "  Spring  ",
        "post_ids": [w.p2.id, w.p1.id],
        "account_ids": [w.a1.id, w.a2.id],
        "targets": [{"chat_id": w.g1.id}, {"chat_id": w.g2.id, "enabled": False}],
        "schedule_type": "interval",
        "interval_seconds": 3600,
        **extra,
    }


async def create(w, user=None, **extra):
    return await w.c.post("/api/v1/campaigns", json=ready_body(w, **extra), headers=auth(user or w.a))


# --- create, read, update ---


async def test_create_returns_the_whole_campaign(world):
    w = world
    r = await create(w, pause_min_seconds=30, pause_max_seconds=45, idle_activity=True, pin=True)
    assert r.status_code == 201, r.text
    c = r.json()
    assert (c["name"], c["status"], c["posts_count"], c["accounts_count"], c["targets_count"]) == (
        "Spring",
        "draft",
        2,
        2,
        2,
    )
    assert [p["post_id"] for p in c["posts"]] == [w.p2.id, w.p1.id]  # the order given
    assert {a["name"] for a in c["accounts"]} == {"Alice", "@bob"}
    assert {(t["title"], t["enabled"]) for t in c["targets"]} == {("Alpha chat", True), ("Beta chat", False)}
    assert (c["pause_min_seconds"], c["pause_max_seconds"], c["idle_activity"], c["pin"]) == (30, 45, True, True)
    assert (c["target_mode"], c["sender_mode"], c["timezone"], c["allow_fallback"]) == ("groups", "any", "UTC", True)
    assert c["problems"] == [] and c["ai"] is None and c["last_run"] is None
    assert c["stats"] == {"sent": 0, "failed": 0, "pending": 0, "skipped": 0}


async def test_create_validation_reports_codes(world):
    w = world

    async def code(**extra):
        r = await create(w, **extra)
        return r.status_code, r.json()["code"]

    assert await code(post_ids=[w.pb.id]) == (404, "POST_NOT_FOUND")  # someone else's post
    assert await code(account_ids=[w.b1.id]) == (404, "ACCOUNT_NOT_FOUND")
    assert await code(targets=[{"chat_id": w.gb.id}]) == (404, "CHAT_NOT_FOUND")
    assert await code(timezone="Mars/Base") == (422, "INVALID_TIMEZONE")
    assert await code(cron="not a cron", schedule_type="cron") == (422, "INVALID_SCHEDULE")
    assert await code(pause_min_seconds=60, pause_max_seconds=30) == (422, "PAUSE_RANGE_INVALID")
    assert await code(starts_at="2026-12-02T00:00:00Z", ends_at="2026-12-01T00:00:00Z") == (422, "END_BEFORE_START")
    assert await code(run_at="2026-12-01T10:00:00") == (422, "NAIVE_DATETIME")
    assert await code(targets=[{"chat_id": w.g1.id, "account_id": w.b1.id}]) == (422, "TARGET_ACCOUNT_NOT_IN_CAMPAIGN")
    assert await code(ai_mode="auto") == (422, "AI_TEMPLATE_REQUIRED")
    assert await code(ai_template_id=99999) == (404, "TEMPLATE_NOT_FOUND")
    schema = await w.c.post("/api/v1/campaigns", json={"name": "", "interval_seconds": 0}, headers=auth(w.a))
    assert (schema.status_code, schema.json()["code"]) == (422, "VALIDATION_ERROR")
    too_short = await w.c.post("/api/v1/campaigns", json={"name": "x", "interval_seconds": 29}, headers=auth(w.a))
    assert (too_short.status_code, too_short.json()["code"]) == (422, "VALIDATION_ERROR")  # 30 s is the floor
    other = await w.c.post("/api/v1/campaigns", json={"name": "x", "target_mode": "everywhere"}, headers=auth(w.a))
    assert other.status_code == 422
    assert (await w.db.scalar(select(Campaign.id))) is None  # nothing half-created is left behind


async def test_campaigns_are_private(world):
    w = world
    mine = (await create(w)).json()
    url = f"/api/v1/campaigns/{mine['id']}"
    for method, path in (("get", ""), ("delete", ""), ("post", "/start"), ("post", "/pause"), ("post", "/stop")):
        r = await getattr(w.c, method)(url + path, headers=auth(w.b))
        assert r.status_code == 404, (method, path)
    assert (await w.c.patch(url, json={"name": "hacked"}, headers=auth(w.b))).status_code == 404
    assert (await w.c.get("/api/v1/campaigns", headers=auth(w.b))).json()["total"] == 0
    assert (await w.c.get("/api/v1/campaigns")).status_code == 401


async def test_update_changes_only_what_is_sent_and_replaces_lists(world):
    w = world
    c = (await create(w, pause_min_seconds=30)).json()
    url = f"/api/v1/campaigns/{c['id']}"
    r = await w.c.patch(
        url, json={"name": "Autumn", "post_ids": [w.p1.id], "targets": [{"chat_id": w.g2.id}]}, headers=auth(w.a)
    )
    body = r.json()
    assert r.status_code == 200, r.text
    assert (body["name"], body["posts_count"], body["targets_count"], body["accounts_count"]) == ("Autumn", 1, 1, 2)
    assert body["interval_seconds"] == 3600 and body["pause_min_seconds"] == 30  # untouched
    cleared = (await w.c.patch(url, json={"pause_min_seconds": None}, headers=auth(w.a))).json()
    assert cleared["pause_min_seconds"] is None and cleared["name"] == "Autumn"
    bad = await w.c.patch(url, json={"cron": "nope", "schedule_type": "cron"}, headers=auth(w.a))
    assert (bad.status_code, bad.json()["code"]) == (422, "INVALID_SCHEDULE")
    assert (await w.c.get(url, headers=auth(w.a))).json()[
        "schedule_type"
    ] == "continuous"  # the failed change did not stick (an interval is saved as continuous, ADR-040)


# --- lifecycle ---


async def test_start_pause_stop_delete(world):
    w = world
    c = (await create(w)).json()
    url = f"/api/v1/campaigns/{c['id']}"
    started = await w.c.post(f"{url}/start", headers=auth(w.a))
    assert started.status_code == 200, started.text
    assert started.json()["campaign"]["status"] == "active" and started.json()["campaign"]["next_run_at"]
    again = await w.c.post(f"{url}/start", headers=auth(w.a))
    assert (again.status_code, again.json()["code"]) == (409, "CAMPAIGN_ALREADY_ACTIVE")
    assert (await w.c.delete(url, headers=auth(w.a))).json()["code"] == "CAMPAIGN_ACTIVE"

    w.db.add(Publication(user_id=w.a.id, campaign_id=c["id"], account_id=w.a1.id, chat_id=w.g1.id, post_id=w.p1.id,
                         scheduled_at=datetime.now(UTC), status=PublicationStatus.PENDING))  # fmt: skip
    await w.db.commit()
    paused = (await w.c.post(f"{url}/pause", headers=auth(w.a))).json()
    assert paused["campaign"]["status"] == "paused" and paused["skipped_sends"] == 1
    assert paused["campaign"]["stats"]["skipped"] == 1
    assert (await w.c.post(f"{url}/pause", headers=auth(w.a))).json()["code"] == "CAMPAIGN_NOT_ACTIVE"

    assert (await w.c.post(f"{url}/start", headers=auth(w.a))).status_code == 200  # resume
    stopped = (await w.c.post(f"{url}/stop", headers=auth(w.a))).json()
    assert stopped["campaign"]["status"] == "finished" and stopped["campaign"]["next_run_at"] is None
    assert (await w.c.delete(url, headers=auth(w.a))).status_code == 204
    assert (await w.c.get(url, headers=auth(w.a))).status_code == 404


async def test_start_says_what_is_missing(world):
    w = world
    c = (await w.c.post("/api/v1/campaigns", json={"name": "Empty"}, headers=auth(w.a))).json()
    assert c["problems"] == ["NO_POSTS", "NO_ACCOUNTS", "NO_TARGETS"]
    r = await w.c.post(f"/api/v1/campaigns/{c['id']}/start", headers=auth(w.a))
    assert (r.status_code, r.json()["code"]) == (422, "CAMPAIGN_NOT_READY")
    assert r.json()["params"]["problems"] == ["NO_POSTS", "NO_ACCOUNTS", "NO_TARGETS"]


async def test_one_time_campaign_in_the_past_is_refused(world):
    w = world
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    c = (await create(w, schedule_type="once", interval_seconds=None, run_at=past)).json()
    r = await w.c.post(f"/api/v1/campaigns/{c['id']}/start", headers=auth(w.a))
    assert (r.status_code, r.json()["code"]) == (422, "RUN_AT_IN_PAST")


# --- list ---


async def test_list_shows_counters_filters_and_review_queue(world):
    w = world
    first = (await create(w)).json()
    second = (await create(w, name="Summer")).json()
    await w.c.post(f"/api/v1/campaigns/{second['id']}/start", headers=auth(w.a))
    w.db.add_all(
        [
            ai_post(w, first["id"], "ai", PostReview.PENDING),
            ai_post(w, first["id"], "ai2", PostReview.APPROVED),
            Publication(user_id=w.a.id, campaign_id=first["id"], account_id=w.a1.id, chat_id=w.g1.id, post_id=w.p1.id,
                        scheduled_at=datetime.now(UTC), status=PublicationStatus.SENT),
            Publication(user_id=w.a.id, campaign_id=first["id"], account_id=w.a1.id, chat_id=w.g1.id, post_id=w.p1.id,
                        scheduled_at=datetime.now(UTC), status=PublicationStatus.FAILED),
        ]
    )  # fmt: skip
    await w.db.commit()

    listing = (await w.c.get("/api/v1/campaigns", headers=auth(w.a))).json()
    assert [c["name"] for c in listing["items"]] == ["Summer", "Spring"]  # newest first
    spring = listing["items"][1]
    assert (spring["posts_count"], spring["accounts_count"], spring["targets_count"]) == (2, 2, 2)
    assert spring["pending_review"] == 1 and spring["stats"] == {"sent": 1, "failed": 1, "pending": 0, "skipped": 0}
    only = (await w.c.get("/api/v1/campaigns", params={"status": "active"}, headers=auth(w.a))).json()
    assert [c["name"] for c in only["items"]] == ["Summer"]
    assert [
        c["name"] for c in (await w.c.get("/api/v1/campaigns", params={"q": "SPR"}, headers=auth(w.a))).json()["items"]
    ] == ["Spring"]


# --- why targets were skipped ---


async def test_last_run_remembers_skipped_targets_with_titles(world):
    w = world
    c = (await create(w, targets=[{"chat_id": w.g1.id}, {"chat_id": w.g2.id}], account_ids=[w.a2.id])).json()
    campaign = await w.db.get(Campaign, c["id"])
    campaign.status, campaign.next_run_at = CampaignStatus.ACTIVE, datetime.now(UTC) - timedelta(minutes=1)
    a2 = await w.db.get(TgAccount, w.a2.id)
    await w.db.commit()
    result = await planner.plan_campaign(w.db, campaign, datetime.now(UTC))
    await w.db.commit()
    assert result.created == 1 and result.skipped == [(w.g2.id, "NO_AVAILABLE_ACCOUNT")]  # a2 is not in Beta chat
    _ = a2
    got = (await w.c.get(f"/api/v1/campaigns/{c['id']}", headers=auth(w.a))).json()
    assert got["last_run"]["created"] == 1 and got["last_run"]["skipped_total"] == 1
    assert got["last_run"]["skipped"] == [
        {"chat_id": w.g2.id, "chat_title": "Beta chat", "reason": "NO_AVAILABLE_ACCOUNT"}
    ]
    row = (await w.c.get("/api/v1/campaigns", headers=auth(w.a))).json()["items"][0]
    assert row["last_run"]["skipped_total"] == 1


# --- target picker ---


async def options(w, **params):
    params.setdefault("account_id", [w.a1.id, w.a2.id])
    r = await w.c.get("/api/v1/campaigns/chat-options", params=params, headers=auth(w.a))
    assert r.status_code == 200, r.text
    return r.json()


async def test_chat_options_list_usable_chats_once(world):
    w = world
    got = await options(w, mode="groups")
    rows = {i["title"]: i for i in got["items"]}
    assert set(rows) == {"Alpha chat", "Beta chat"}  # not the muted chat, not channels
    assert (rows["Alpha chat"]["accounts"], rows["Alpha chat"]["usable_accounts"]) == (2, 2)  # one row, two accounts
    assert (rows["Beta chat"]["accounts"], rows["Beta chat"]["usable_accounts"]) == (1, 1)
    assert got["total"] == 2
    assert {i["title"] for i in (await options(w, mode="channels"))["items"]} == {"News"}  # channel with comments only
    mixed = await options(w, mode="mixed")
    assert {i["title"] for i in mixed["items"]} == {"Alpha chat", "Beta chat", "News"}
    assert next(i for i in mixed["items"] if i["title"] == "News")["has_comments"] is True


async def test_chat_options_filters_and_privacy(world):
    w = world
    assert {i["title"] for i in (await options(w, account_id=[w.a2.id]))["items"]} == {"Alpha chat"}
    assert {i["title"] for i in (await options(w, q="BET"))["items"]} == {"Beta chat"}
    assert {i["title"] for i in (await options(w, q="alph"))["items"]} == {"Alpha chat"}  # also @username
    folder = await w.db.scalar(select(AccountFolder.id))
    assert {i["title"] for i in (await options(w, mode="mixed", folder_id=folder))["items"]} == {"Alpha chat", "News"}
    assert (await options(w, folder_id=99999))["items"] == []
    assert (await options(w, account_id=[w.b1.id]))["items"] == []  # another user's account shows nothing
    assert (await options(w, limit=1))["total"] == 2
    everything = await w.c.get(
        "/api/v1/campaigns/chat-options/all", params={"account_id": [w.a1.id, w.a2.id], "q": "chat"}, headers=auth(w.a)
    )
    assert [i["title"] for i in everything.json()] == ["Alpha chat", "Beta chat"]  # whole answer, no paging
    assert (await w.c.get("/api/v1/campaigns/chat-options", headers=auth(w.a))).status_code == 422  # needs accounts


async def test_excluded_links_do_not_count_as_usable(world):
    w = world
    link = await w.db.scalar(
        select(AccountChat).where(AccountChat.account_id == w.a2.id, AccountChat.chat_id == w.g1.id)
    )
    link.is_excluded = True
    await w.db.commit()
    alpha = next(i for i in (await options(w))["items"] if i["title"] == "Alpha chat")
    assert (alpha["accounts"], alpha["usable_accounts"]) == (2, 1)
    only_a2 = await options(w, account_id=[w.a2.id])
    assert only_a2["items"] == []  # nobody left who may send there


# --- AI posts ---


async def ai_campaign_row(w, mode="approval", **extra):
    return (await create(w, ai_template_id=w.tpl.id, ai_mode=mode, ai_buffer=2, post_ids=[], **extra)).json()


async def test_ai_posts_review_flow(world, monkeypatch):
    w = world
    c = await ai_campaign_row(w)
    assert c["ai"] == {"template_name": "Cafe", "ready": 0, "pending": 0} and c["problems"] == []
    monkeypatch.setattr("app.services.ai.generator.make_client", lambda: fake_client(["<b>One</b>", "Two"]))
    r = await w.c.post(f"/api/v1/campaigns/{c['id']}/ai-posts/generate", headers=auth(w.a))
    assert r.status_code == 201, r.text
    assert r.json() == {"created": 2, "ready": 0, "pending": 2}
    again = await w.c.post(f"/api/v1/campaigns/{c['id']}/ai-posts/generate", headers=auth(w.a))
    assert again.json()["created"] == 0  # the buffer is full

    pending = (await w.c.get(f"/api/v1/campaigns/{c['id']}/ai-posts", headers=auth(w.a))).json()
    assert (
        pending["total"] == 2
        and pending["items"][0]["html"] == "<b>One</b>"
        and pending["items"][0]["review_status"] == "pending"
    )
    row = (await w.c.get("/api/v1/campaigns", headers=auth(w.a))).json()["items"][0]
    assert row["pending_review"] == 2

    ids = [p["id"] for p in pending["items"]]
    done = await w.c.post(
        f"/api/v1/campaigns/{c['id']}/ai-posts/review",
        json={"post_ids": [ids[0]], "action": "approve"},
        headers=auth(w.a),
    )
    assert done.json() == {"changed": 1}
    rejected = await w.c.post(
        f"/api/v1/campaigns/{c['id']}/ai-posts/review",
        json={"post_ids": [ids[1]], "action": "reject"},
        headers=auth(w.a),
    )
    assert rejected.json() == {"changed": 1}
    detail = (await w.c.get(f"/api/v1/campaigns/{c['id']}", headers=auth(w.a))).json()
    assert detail["ai"]["ready"] == 1 and detail["ai"]["pending"] == 0
    approved = (
        await w.c.get(f"/api/v1/campaigns/{c['id']}/ai-posts", params={"review": "approved"}, headers=auth(w.a))
    ).json()
    assert [p["text"] for p in approved["items"]] == ["One"]
    nothing = await w.c.post(
        f"/api/v1/campaigns/{c['id']}/ai-posts/review", json={"post_ids": ids, "action": "approve"}, headers=auth(w.a)
    )
    assert nothing.json() == {"changed": 0}  # already decided


async def test_ai_posts_stay_inside_their_campaign_and_user(world):
    w = world
    mine, other = await ai_campaign_row(w), await ai_campaign_row(w, name="Other")
    post = Post(
        user_id=w.a.id, campaign_id=other["id"], text="x", review_status=PostReview.PENDING, source=PostSource.AI
    )
    w.db.add(post)
    await w.db.commit()
    r = await w.c.post(
        f"/api/v1/campaigns/{mine['id']}/ai-posts/review",
        json={"post_ids": [post.id], "action": "approve"},
        headers=auth(w.a),
    )
    assert r.json() == {"changed": 0}  # not this campaign's post
    for path in ("ai-posts", "ai-posts/generate"):
        method = w.c.get if path == "ai-posts" else w.c.post
        assert (await method(f"/api/v1/campaigns/{mine['id']}/{path}", headers=auth(w.b))).status_code == 404
    blocked = await w.c.post(
        f"/api/v1/campaigns/{mine['id']}/ai-posts/review", json={"post_ids": [], "action": "approve"}, headers=auth(w.a)
    )
    assert blocked.status_code == 422


async def test_generate_needs_an_ai_campaign(world):
    w = world
    c = (await create(w)).json()
    r = await w.c.post(f"/api/v1/campaigns/{c['id']}/ai-posts/generate", headers=auth(w.a))
    assert r.status_code == 201 and r.json()["created"] == 0  # AI is off: nothing to fill


async def test_ai_campaign_planner_reports_a_missing_approved_post(world):
    w = world
    c = await ai_campaign_row(w)
    campaign = await w.db.get(Campaign, c["id"])
    campaign.status, campaign.next_run_at = CampaignStatus.ACTIVE, datetime.now(UTC) - timedelta(minutes=1)
    await w.db.commit()
    result = await planner.plan_campaign(w.db, campaign)
    await w.db.commit()
    assert result.skipped == [(0, "AI_POST_NOT_READY")]
    got = (await w.c.get(f"/api/v1/campaigns/{c['id']}", headers=auth(w.a))).json()
    assert got["last_run"]["skipped"] == [{"chat_id": 0, "chat_title": None, "reason": "AI_POST_NOT_READY"}]
    assert campaign.ai_mode == CampaignAiMode.APPROVAL
    _ = ai_campaign


# --- private messages to a list of people (ADR-044) ---


async def test_direct_list_is_added_read_and_cleared(world):
    w = world
    c = (await create(w, target_mode="direct")).json()
    assert c["target_mode"] == "direct" and c["direct_enabled"] is True and c["recipients_total"] == 0
    url = f"/api/v1/campaigns/{c['id']}/recipients"
    r = await w.c.post(
        url, json={"text": "@alpha_one t.me/beta_two\n+380501112233\n@ALPHA_ONE\n777\nx"}, headers=auth(w.a)
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["added"], body["duplicates"], body["total"]) == (3, 1, 3)
    assert {(x["raw"], x["code"]) for x in body["rejected"]} == {("777", "ID_NOT_SUPPORTED"), ("x", "INVALID")}
    assert (await w.c.get(f"/api/v1/campaigns/{c['id']}", headers=auth(w.a))).json()["recipients_total"] == 3
    page = (await w.c.get(url, headers=auth(w.a))).json()
    assert page["total"] == 3 and {i["status"] for i in page["items"]} == {"pending"}
    assert (await w.c.get(url, params={"status": "sent"}, headers=auth(w.a))).json()["total"] == 0
    counts = (await w.c.get(f"{url}/counts", headers=auth(w.a))).json()
    assert counts == {"pending": 3, "queued": 0, "sent": 0, "failed": 0, "skipped": 0}
    cleared = (await w.c.delete(url, headers=auth(w.a))).json()
    assert cleared == {"removed": 3, "total": 0}


async def test_direct_list_belongs_to_its_owner(world):
    w = world
    c = (await create(w, target_mode="direct")).json()
    url = f"/api/v1/campaigns/{c['id']}/recipients"
    assert (await w.c.post(url, json={"text": "@alpha_one"}, headers=auth(w.b))).status_code == 404
    assert (await w.c.get(url, headers=auth(w.b))).status_code == 404
    assert (await w.c.delete(url, headers=auth(w.b))).status_code == 404
    assert (await w.c.post(url, json={"text": ""}, headers=auth(w.a))).status_code == 422


async def test_a_campaign_of_private_messages_needs_no_groups(world):
    w = world
    body = ready_body(w, target_mode="direct", targets=[])
    c = (await w.c.post("/api/v1/campaigns", json=body, headers=auth(w.a))).json()
    r = await w.c.post(f"/api/v1/campaigns/{c['id']}/start", headers=auth(w.a))
    assert r.status_code == 422 and "NO_RECIPIENTS" in r.text  # a private-messages campaign without people
    await w.c.post(f"/api/v1/campaigns/{c['id']}/recipients", json={"text": "@alpha_one"}, headers=auth(w.a))
    r = await w.c.post(f"/api/v1/campaigns/{c['id']}/start", headers=auth(w.a))
    assert r.status_code == 200, r.text
