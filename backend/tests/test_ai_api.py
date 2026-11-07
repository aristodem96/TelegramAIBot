from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.api.deps import get_throttle
from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import AiTemplate, AiUsage, Post, User
from app.models.enums import PostSource
from app.services.ai import generator
from app.services.auth import Throttle

from tests.test_ai_generator import fake_client  # isort: skip
from tests.test_auth import FakeCounter  # isort: skip

EMOJI_ID = 5368324170671202286


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db, monkeypatch):
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.commit()
    app = create_app()
    counter = FakeCounter()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_throttle] = lambda: Throttle(counter)
    state = type("S", (), {"client": fake_client(["<b>One</b>", "Two", "Three"])})()
    monkeypatch.setattr(generator, "make_client", lambda: state.client)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type("W", (), dict(c=client, a=a, b=b, db=db, ai=state, counter=counter))


async def generate(w, user=None, **body):
    return await w.c.post("/api/v1/ai/generate", json=body, headers=auth(user or w.a))


# --- generate ---


async def test_generate_returns_checked_variants_and_records_tokens(world):
    w = world
    w.ai.client = fake_client(["<b>One</b> 🔥", "<i>broken", "x" * 1100])
    r = await generate(w, task="Coffee shop promo", variants=3, with_media=True)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["usage"] == {
        "input_tokens": 100,
        "output_tokens": 50,
        "cache_read_tokens": 10,
        "cache_write_tokens": 0,
        "total": 160,
    }
    one, broken, long = body["variants"]
    assert (one["ok"], one["text"], one["entities"][0]["type"], one["length"]) == (True, "One 🔥", "bold", 6)
    assert broken["ok"] is False and broken["format_errors"] and broken["issues"] == []
    assert long["ok"] is False and [i["code"] for i in long["issues"]] == [
        "CAPTION_TOO_LONG",
        "CAPTION_FITS_PREMIUM",
    ]  # media: the 1024 limit of a regular account
    row = await w.db.scalar(select(AiUsage).where(AiUsage.user_id == w.a.id))
    assert (row.kind, row.input_tokens, row.output_tokens) == ("generate", 100, 50)
    assert await w.db.scalar(select(AiUsage).where(AiUsage.user_id == w.b.id)) is None


async def test_generate_needs_a_task_and_a_configured_ai(world, monkeypatch):
    w = world
    empty = await generate(w, task="  ")
    assert (empty.status_code, empty.json()["code"]) == (400, "EMPTY_TASK")
    assert (await generate(w)).json()["code"] == "EMPTY_TASK"
    too_long = await generate(w, task="x" * 4001)
    assert too_long.status_code == 422  # the schema stops it before the AI is asked
    monkeypatch.undo()  # the real make_client
    monkeypatch.setattr(get_settings(), "anthropic_api_key", None)
    off = await generate(w, task="hello")
    assert (off.status_code, off.json()["code"]) == (400, "AI_NOT_CONFIGURED")
    assert await w.db.scalar(select(AiUsage)) is None  # a failed request costs nothing


async def test_generate_with_premium_emoji_uses_only_the_users_own(world):
    w = world
    w.db.add(
        Post(
            user_id=w.a.id,
            text="x 😀",
            entities=[{"type": "custom_emoji", "offset": 2, "length": 2, "document_id": EMOJI_ID}],
            has_premium_content=True,
        )
    )
    await w.db.commit()
    own = f'<tg-emoji emoji-id="{EMOJI_ID}">😀</tg-emoji> hi'
    invented = '<tg-emoji emoji-id="999999999">😀</tg-emoji> hi'
    w.ai.client = fake_client([own, invented])
    body = (await generate(w, task="promo", premium_emoji=True)).json()
    assert [v["ok"] for v in body["variants"]] == [True, False]
    assert body["variants"][0]["entities"][0]["document_id"] == str(EMOJI_ID)  # a string, not a rounded number
    assert "Unknown Premium emoji" in body["variants"][1]["format_errors"][0]
    system = w.ai.client.messages.calls[0]["system"]
    assert any(str(EMOJI_ID) in block["text"] for block in system)  # the AI was given the user's set

    plain = (await generate(w, user=w.b, task="promo", premium_emoji=True)).json()  # nobody else's emoji leak
    assert all(str(EMOJI_ID) not in block["text"] for block in w.ai.client.messages.calls[-1]["system"])
    assert plain["variants"]


async def test_generate_from_a_template(world):
    w = world
    t = AiTemplate(user_id=w.a.id, name="Cafe", task="Promote the cafe", brand="Cosy place on Main St", variants=2)
    other = AiTemplate(user_id=w.b.id, name="Secret", task="Private")
    w.db.add_all([t, other])
    await w.db.commit()
    r = await generate(w, template_id=t.id)
    assert r.status_code == 200 and len(r.json()["variants"]) == 2
    call = w.ai.client.messages.calls[0]
    assert "Promote the cafe" in call["messages"][0]["content"]
    assert any("Cosy place on Main St" in b["text"] for b in call["system"])
    assert (await generate(w, template_id=other.id)).status_code == 404
    assert (await generate(w, template_id=99999)).status_code == 404
    assert (await w.db.scalar(select(AiUsage).where(AiUsage.user_id == w.a.id))).kind == "generate"


async def test_ai_requests_are_rate_limited(world):
    w = world
    for _ in range(60):
        assert (await generate(w, task="x")).status_code == 200
    assert (await generate(w, task="x")).status_code == 429


# --- edit ---


async def make_post(w, user=None, **kw):
    post = Post(user_id=(user or w.a).id, text=kw.pop("text", "Sale today"), entities=kw.pop("entities", []), **kw)
    w.db.add(post)
    await w.db.commit()
    return post


async def test_edit_a_saved_post(world):
    w = world
    post = await make_post(w, text="Sale today", entities=[{"type": "bold", "offset": 0, "length": 4}])
    w.ai.client = fake_client(["<b>Sale</b>!"])
    r = await w.c.post(
        "/api/v1/ai/edit", json={"post_id": post.id, "action": "shorten", "instruction": "punchy"}, headers=auth(w.a)
    )
    assert r.status_code == 200, r.text
    assert r.json()["variants"][0]["ok"] is True
    content = w.ai.client.messages.calls[0]["messages"][0]["content"]
    assert "Action: shorten" in content and "<b>Sale</b> today" in content and "punchy" in content and "4096" in content
    assert (await w.db.scalar(select(AiUsage).where(AiUsage.user_id == w.a.id))).kind == "edit"


async def test_edit_uses_the_caption_limit_when_the_post_has_media(world):
    w = world
    post = await make_post(w, media=[{"media_id": 1, "type": "photo", "size": 5, "filename": "a.png"}])
    await w.c.post("/api/v1/ai/edit", json={"post_id": post.id, "action": "expand"}, headers=auth(w.a))
    assert "1024" in w.ai.client.messages.calls[0]["messages"][0]["content"]


async def test_edit_unsaved_text_and_its_errors(world):
    w = world
    r = await w.c.post(
        "/api/v1/ai/edit",
        json={"html": "<i>Hello</i>", "action": "translate", "language": "Ukrainian"},
        headers=auth(w.a),
    )
    assert r.status_code == 200
    assert "Target language: Ukrainian" in w.ai.client.messages.calls[0]["messages"][0]["content"]
    no_lang = await w.c.post("/api/v1/ai/edit", json={"html": "x", "action": "translate"}, headers=auth(w.a))
    assert (no_lang.status_code, no_lang.json()["code"]) == (400, "NO_LANGUAGE")
    nothing = await w.c.post("/api/v1/ai/edit", json={"action": "rewrite"}, headers=auth(w.a))
    assert (nothing.status_code, nothing.json()["code"]) == (400, "EMPTY_POST")
    bad = await w.c.post("/api/v1/ai/edit", json={"html": "x", "action": "paint"}, headers=auth(w.a))
    assert bad.status_code == 422
    too_many = await w.c.post(
        "/api/v1/ai/edit", json={"html": "x", "action": "rewrite", "variants": 4}, headers=auth(w.a)
    )
    assert too_many.status_code == 422


async def test_edit_keeps_premium_emoji_and_rejects_invented_ones(world):
    w = world
    own = f'<tg-emoji emoji-id="{EMOJI_ID}">😀</tg-emoji> hi'
    post = await make_post(
        w,
        text="😀 hi",
        entities=[{"type": "custom_emoji", "offset": 0, "length": 2, "document_id": EMOJI_ID}],
        has_premium_content=True,
    )
    w.ai.client = fake_client([own + " again", '<tg-emoji emoji-id="1234">😀</tg-emoji> new'])
    body = (
        await w.c.post(
            "/api/v1/ai/edit", json={"post_id": post.id, "action": "rewrite", "variants": 2}, headers=auth(w.a)
        )
    ).json()
    assert [v["ok"] for v in body["variants"]] == [True, False]
    assert f'emoji-id="{EMOJI_ID}"' in w.ai.client.messages.calls[0]["messages"][0]["content"]


async def test_edit_does_not_touch_other_users_posts(world):
    w = world
    post = await make_post(w, user=w.b)
    r = await w.c.post("/api/v1/ai/edit", json={"post_id": post.id, "action": "rewrite"}, headers=auth(w.a))
    assert r.status_code == 404 and w.ai.client.messages.calls == []


async def test_ai_variant_is_saved_as_an_ai_post(world):
    w = world
    r = await w.c.post(
        "/api/v1/posts", json={"html": "<b>x</b>", "source": "ai", "premium_fallback": True}, headers=auth(w.a)
    )
    assert r.status_code == 201 and r.json()["source"] == "ai"
    assert (await w.db.get(Post, r.json()["id"])).source == PostSource.AI
    refused = await w.c.post("/api/v1/posts", json={"html": "x", "source": "import"}, headers=auth(w.a))
    assert refused.status_code == 422  # only the editor and the AI can be the author through the API


# --- templates ---


async def test_template_crud_and_privacy(world):
    w = world
    r = await w.c.post(
        "/api/v1/ai/templates",
        json={"name": " Cafe ", "task": "Promote", "brand": "Cosy", "variants": 4, "premium_emoji": True},
        headers=auth(w.a),
    )
    assert r.status_code == 201, r.text
    t = r.json()
    assert (t["name"], t["brand"], t["variants"], t["premium_emoji"], t["with_media"]) == (
        "Cafe",
        "Cosy",
        4,
        True,
        False,
    )

    url = f"/api/v1/ai/templates/{t['id']}"
    assert (await w.c.get(url, headers=auth(w.b))).status_code == 404
    assert (await w.c.patch(url, json={"name": "x"}, headers=auth(w.b))).status_code == 404
    assert (await w.c.delete(url, headers=auth(w.b))).status_code == 404
    assert (await w.c.get("/api/v1/ai/templates", headers=auth(w.b))).json() == []

    patched = (await w.c.patch(url, json={"task": "New task", "with_media": True}, headers=auth(w.a))).json()
    assert (patched["task"], patched["with_media"], patched["brand"], patched["name"]) == (
        "New task",
        True,
        "Cosy",
        "Cafe",
    )
    cleared = (await w.c.patch(url, json={"brand": None}, headers=auth(w.a))).json()
    assert cleared["brand"] is None and cleared["task"] == "New task"

    assert [x["id"] for x in (await w.c.get("/api/v1/ai/templates", headers=auth(w.a))).json()] == [t["id"]]
    assert (await w.c.delete(url, headers=auth(w.a))).status_code == 204
    assert (await w.c.get(url, headers=auth(w.a))).status_code == 404


async def test_template_validation(world):
    w = world
    url = "/api/v1/ai/templates"
    empty = await w.c.post(url, json={"name": "x", "task": "   "}, headers=auth(w.a))
    assert (empty.status_code, empty.json()["code"]) == (400, "EMPTY_TASK")
    assert (await w.c.post(url, json={"name": "", "task": "x"}, headers=auth(w.a))).status_code == 422
    assert (await w.c.post(url, json={"name": "x", "task": "x", "variants": 9}, headers=auth(w.a))).status_code == 422
    t = (await w.c.post(url, json={"name": "x", "task": "x"}, headers=auth(w.a))).json()
    blank = await w.c.patch(f"{url}/{t['id']}", json={"task": "  "}, headers=auth(w.a))
    assert (blank.status_code, blank.json()["code"]) == (400, "EMPTY_TASK")


# --- usage ---


async def test_usage_report(world):
    w = world
    now = datetime.now(UTC)

    def row(user, kind, days_ago, i, o, cr=0, cw=0):
        return AiUsage(user_id=user.id, kind=kind, model="m", input_tokens=i, output_tokens=o, cache_read_tokens=cr,
                       cache_write_tokens=cw, created_at=now - timedelta(days=days_ago))  # fmt: skip

    w.db.add_all(
        [
            row(w.a, "generate", 1, 100, 50, 10),
            row(w.a, "generate", 1, 200, 100),
            row(w.a, "edit", 3, 40, 10, 0, 5),
            row(w.a, "generate", 60, 999, 999),  # outside the period
            row(w.b, "generate", 1, 5000, 5000),  # someone else's
        ]
    )
    await w.db.commit()
    r = (await w.c.get("/api/v1/ai/usage", headers=auth(w.a))).json()
    assert (r["days"], r["requests"], r["input_tokens"], r["output_tokens"]) == (30, 3, 340, 160)
    assert (r["cache_read_tokens"], r["cache_write_tokens"], r["total"]) == (10, 5, 515)
    assert [(k["kind"], k["requests"], k["tokens"]) for k in r["by_kind"]] == [("generate", 2, 460), ("edit", 1, 55)]
    assert [(d["requests"], d["tokens"]) for d in r["by_day"]] == [(1, 55), (2, 460)]  # oldest first
    wide = (await w.c.get("/api/v1/ai/usage", params={"days": 90}, headers=auth(w.a))).json()
    assert wide["requests"] == 4 and wide["total"] == 515 + 1998
    assert (await w.c.get("/api/v1/ai/usage", params={"days": 0}, headers=auth(w.a))).status_code == 422
