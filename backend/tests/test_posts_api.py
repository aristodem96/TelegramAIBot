import contextlib
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import select

from app.api.deps import get_result_store, get_throttle
from app.api.queue import Queue, get_queue
from app.core import crypto
from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import AccountChat, Chat, Post, Publication, TgAccount, User
from app.models.enums import AccountStatus, ChatType, PostSource, PublicationStatus
from app.services.job_results import ResultStore
from app.services.telegram.saved_import import ImportError_, SavedItem
from app.workers import tg_worker

from tests.test_auth import FakeCounter  # isort: skip
from tests.test_joining_api import FakePool, FakeRedis  # isort: skip

EMOJI_ID = 5368324170671202286  # does not fit a JavaScript number


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "media_root", str(tmp_path / "media"))
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()

    def acct(user, i, **kw) -> TgAccount:
        return TgAccount(user_id=user.id, tg_user_id=i, session_enc=crypto.encrypt("S"), **kw)

    regular, premium, dead = (
        acct(a, 1, first_name="Reg"),
        acct(a, 2, first_name="Prem", is_premium=True),
        acct(a, 3, status=AccountStatus.DEAD),
    )
    other = acct(b, 4)
    group = Chat(tg_chat_id=-1001, type=ChatType.SUPERGROUP, title="Chat")
    db.add_all([regular, premium, dead, other, group])
    await db.flush()
    rights = {"send_text": True, "send_photos": True, "embed_links": False, "slowmode_applies": False}
    db.add_all(
        [
            AccountChat(account_id=regular.id, chat_id=group.id, rights=rights),
            AccountChat(account_id=premium.id, chat_id=group.id, rights=rights),
            AccountChat(account_id=dead.id, chat_id=group.id, rights=rights),
            AccountChat(account_id=other.id, chat_id=group.id, rights=rights),
        ]
    )
    await db.commit()

    app = create_app()
    pool, redis, counter = FakePool(), FakeRedis(), FakeCounter()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_queue] = lambda: Queue(pool)
    app.dependency_overrides[get_throttle] = lambda: Throttle(counter)
    app.dependency_overrides[get_result_store] = lambda: ResultStore(redis)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type(
            "W",
            (),
            dict(c=client, a=a, b=b, regular=regular, premium=premium, dead=dead, other=other, group=group,
                 pool=pool, redis=redis, db=db, media=tmp_path / "media"),
        )  # fmt: skip


from app.services.auth import Throttle  # noqa: E402  isort: skip


async def upload(w, user, name="pic.png", data=b"\x89PNG-data", mime="image/png", **form):
    return await w.c.post("/api/v1/media", files=[("files", (name, data, mime))], data=form, headers=auth(user))


# --- media ---


async def test_upload_list_file_and_delete(world):
    w = world
    r = await upload(w, w.a)
    assert r.status_code == 201, r.text
    item = r.json()["items"][0]
    assert (item["kind"], item["filename"], item["size"], item["used_in_posts"]) == ("photo", "pic.png", 9, 0)
    again = await upload(w, w.a)  # the same content: stored once
    assert again.json()["items"][0]["id"] == item["id"]

    listing = (await w.c.get("/api/v1/media", headers=auth(w.a))).json()
    assert listing["total"] == 1
    assert (await w.c.get("/api/v1/media", params={"kind": "video"}, headers=auth(w.a))).json()["total"] == 0
    assert (await w.c.get("/api/v1/media", params={"q": "PIC"}, headers=auth(w.a))).json()["total"] == 1

    file = await w.c.get(f"/api/v1/media/{item['id']}/file", headers=auth(w.a))
    assert file.status_code == 200 and file.content == b"\x89PNG-data"
    assert file.headers["content-type"] == "image/png" and file.headers["x-content-type-options"] == "nosniff"
    assert "inline" in file.headers["content-disposition"]

    assert (await w.c.get(f"/api/v1/media/{item['id']}", headers=auth(w.b))).status_code == 404
    assert (await w.c.delete(f"/api/v1/media/{item['id']}", headers=auth(w.b))).status_code == 404
    assert (await w.c.delete(f"/api/v1/media/{item['id']}", headers=auth(w.a))).status_code == 204
    assert (await w.c.get(f"/api/v1/media/{item['id']}", headers=auth(w.a))).status_code == 404
    assert not list(w.media.rglob("*.png"))  # the file left the disk too


async def test_non_images_are_downloads_not_pages(world):
    w = world
    r = await upload(w, w.a, name="page.html", data=b"<script>alert(1)</script>", mime="text/html")
    item = r.json()["items"][0]
    assert item["kind"] == "document"
    file = await w.c.get(f"/api/v1/media/{item['id']}/file", headers=auth(w.a))
    assert file.headers["content-type"] == "application/octet-stream"
    assert "attachment" in file.headers["content-disposition"]
    assert "sandbox" in file.headers["content-security-policy"]


async def test_upload_refuses_empty_and_big_files_but_keeps_the_rest(world, monkeypatch):
    w = world
    monkeypatch.setattr(get_settings(), "media_upload_max_mb", 1)
    r = await w.c.post(
        "/api/v1/media",
        files=[
            ("files", ("ok.png", b"\x89PNG-data", "image/png")),
            ("files", ("empty.png", b"", "image/png")),
            ("files", ("big.mp4", b"0" * (1024 * 1024 + 1), "video/mp4")),
        ],
        headers=auth(w.a),
    )
    body = r.json()
    assert [i["filename"] for i in body["items"]] == ["ok.png"]
    assert [(f["filename"], f["code"]) for f in body["failed"]] == [
        ("empty.png", "EMPTY_FILE"),
        ("big.mp4", "UPLOAD_TOO_BIG"),
    ]
    assert body["failed"][1]["params"] == {"max_mb": 1}
    assert not list((w.media / ".uploads").glob("*.part"))  # no leftovers


async def test_as_document_and_media_in_use(world):
    w = world
    doc = (await upload(w, w.a, as_document="true")).json()["items"][0]
    assert doc["kind"] == "document"
    post = await w.c.post("/api/v1/posts", json={"html": "hi", "media_ids": [doc["id"]]}, headers=auth(w.a))
    assert post.status_code == 201
    blocked = await w.c.delete(f"/api/v1/media/{doc['id']}", headers=auth(w.a))
    assert (blocked.status_code, blocked.json()["code"]) == (409, "MEDIA_IN_USE")
    assert blocked.json()["params"]["posts"] == 1
    assert (await w.c.get(f"/api/v1/media/{doc['id']}", headers=auth(w.a))).json()["used_in_posts"] == 1
    await w.c.delete(f"/api/v1/posts/{post.json()['id']}", headers=auth(w.a))
    assert (await w.c.delete(f"/api/v1/media/{doc['id']}", headers=auth(w.a))).status_code == 204


# --- posts ---


async def test_create_edit_roundtrip_with_premium_emoji(world):
    w = world
    html = f'<b>Hello</b> <tg-emoji emoji-id="{EMOJI_ID}">😀</tg-emoji> <a href="https://x.io">link</a>'
    r = await w.c.post("/api/v1/posts", json={"html": html, "title": " Promo "}, headers=auth(w.a))
    assert r.status_code == 201, r.text
    post = r.json()
    assert post["title"] == "Promo" and post["has_premium_content"] is True and post["source"] == "editor"
    assert post["text"] == "Hello 😀 link" and post["html"] == html
    emoji = next(e for e in post["entities"] if e["type"] == "custom_emoji")
    assert emoji["document_id"] == str(EMOJI_ID)  # a string: a JSON number would be rounded by the browser
    stored = await w.db.get(Post, post["id"])
    assert stored.entities[1]["document_id"] == EMOJI_ID  # the database keeps the number

    patched = await w.c.patch(
        f"/api/v1/posts/{post['id']}",
        json={"html": "plain", "premium_fallback": True, "title": None},
        headers=auth(w.a),
    )
    body = patched.json()
    assert (body["title"], body["has_premium_content"], body["premium_fallback"]) == (None, False, True)
    unchanged = await w.c.patch(f"/api/v1/posts/{post['id']}", json={"title": "T"}, headers=auth(w.a))
    assert unchanged.json()["html"] == "plain" and unchanged.json()["title"] == "T"


async def test_post_errors(world):
    w = world
    url = "/api/v1/posts"
    broken = await w.c.post(url, json={"html": "<b>open"}, headers=auth(w.a))
    assert (broken.status_code, broken.json()["code"]) == (422, "INVALID_POST_FORMAT")
    empty = await w.c.post(url, json={"html": "  "}, headers=auth(w.a))
    assert (empty.status_code, empty.json()["code"]) == (422, "POST_EMPTY")
    nomedia = await w.c.post(url, json={"html": "x", "media_ids": [999]}, headers=auth(w.a))
    assert (nomedia.status_code, nomedia.json()["code"]) == (404, "MEDIA_NOT_FOUND")
    foreign = (await upload(w, w.b)).json()["items"][0]["id"]
    assert (await w.c.post(url, json={"html": "x", "media_ids": [foreign]}, headers=auth(w.a))).status_code == 404
    too_many = await w.c.post(url, json={"html": "x", "media_ids": list(range(1, 12))}, headers=auth(w.a))
    assert too_many.status_code == 422


async def test_list_filters_and_privacy(world):
    w = world
    media = (await upload(w, w.a)).json()["items"][0]["id"]
    mk = lambda **b: w.c.post("/api/v1/posts", json=b, headers=auth(w.a))  # noqa: E731
    await mk(html="Crypto news", title="First")
    await mk(html="With picture", media_ids=[media])
    await mk(html=f'<tg-emoji emoji-id="{EMOJI_ID}">😀</tg-emoji> premium')
    w.db.add(Post(user_id=w.a.id, text="campaign AI post", campaign_id=None, source=PostSource.AI))
    await w.db.commit()
    await w.c.post("/api/v1/posts", json={"html": "Mallory"}, headers=auth(w.b))

    async def texts(**params):
        r = await w.c.get("/api/v1/posts", params=params, headers=auth(w.a))
        assert r.status_code == 200, r.text
        return sorted(i["text_preview"] for i in r.json()["items"])

    assert len(await texts()) == 4  # nothing of Mallory's
    assert await texts(q="crypto") == ["Crypto news"]
    assert await texts(q="first") == ["Crypto news"]  # the title is searched too
    assert await texts(has_media="true") == ["With picture"]
    assert "With picture" not in await texts(has_media="false")
    assert await texts(premium="true") == ["😀 premium"]
    assert await texts(source="ai") == ["campaign AI post"]
    assert await texts(q="%") == []


async def test_post_privacy_and_delete_rules(world):
    w = world
    post = (await w.c.post("/api/v1/posts", json={"html": "x"}, headers=auth(w.a))).json()
    url = f"/api/v1/posts/{post['id']}"
    for method in ("get", "delete"):
        assert (await getattr(w.c, method)(url, headers=auth(w.b))).status_code == 404
    assert (await w.c.patch(url, json={"title": "no"}, headers=auth(w.b))).status_code == 404

    w.db.add(Publication(user_id=w.a.id, account_id=w.regular.id, chat_id=w.group.id, post_id=post["id"],
                         scheduled_at=datetime.now(UTC), status=PublicationStatus.SENT))  # fmt: skip
    await w.db.commit()
    refused = await w.c.delete(url, headers=auth(w.a))
    assert (refused.status_code, refused.json()["code"]) == (409, "POST_HAS_HISTORY")
    assert (await w.c.delete(url, params={"with_history": "true"}, headers=auth(w.a))).status_code == 204


# --- validation ---


async def test_draft_validation_for_both_kinds_of_account(world):
    w = world
    html = f'<tg-emoji emoji-id="{EMOJI_ID}">😀</tg-emoji> hi'
    r = await w.c.post("/api/v1/posts/validate", json={"html": html}, headers=auth(w.a))
    body = r.json()
    assert body["format_errors"] == [] and body["has_premium_content"] is True and body["length"] == len("😀 hi") + 1
    assert body["premium"]["ok"] is True
    assert [i["code"] for i in body["regular"]["issues"]] == ["PREMIUM_REQUIRED"] and body["regular"]["ok"] is False
    assert body["entities"][0]["document_id"] == str(EMOJI_ID)

    soft = await w.c.post("/api/v1/posts/validate", json={"html": html, "premium_fallback": True}, headers=auth(w.a))
    assert soft.json()["regular"]["ok"] is True
    assert soft.json()["regular"]["issues"][0] == {
        "level": "warning", "code": "CUSTOM_EMOJI_REPLACED",
        "message": "Account has no Premium: custom emoji will be sent as regular", "params": {},
    }  # fmt: skip


async def test_draft_validation_reports_broken_html_without_an_http_error(world):
    w = world
    r = await w.c.post("/api/v1/posts/validate", json={"html": "<b>open"}, headers=auth(w.a))
    assert r.status_code == 200
    body = r.json()
    assert body["format_errors"] and body["regular"] is None and body["premium"] is None


async def test_draft_validation_counts_media_and_length(world):
    w = world
    media = (await upload(w, w.a)).json()["items"][0]["id"]
    long = "x" * 1100  # over a caption for a regular account, fine for Premium
    body = (
        await w.c.post("/api/v1/posts/validate", json={"html": long, "media_ids": [media]}, headers=auth(w.a))
    ).json()
    assert [i["code"] for i in body["regular"]["issues"]] == ["CAPTION_TOO_LONG", "CAPTION_FITS_PREMIUM"]
    assert body["premium"]["ok"] is True
    missing = await w.c.post("/api/v1/posts/validate", json={"html": "x", "media_ids": [12345]}, headers=auth(w.a))
    assert missing.status_code == 404


async def test_emoji_palette_comes_from_own_posts(world):
    w = world
    await w.c.post("/api/v1/posts", json={"html": f'<tg-emoji emoji-id="{EMOJI_ID}">😀</tg-emoji>'}, headers=auth(w.a))
    mine = (await w.c.get("/api/v1/posts/emoji", headers=auth(w.a))).json()
    assert mine == [{"document_id": str(EMOJI_ID), "char": "😀"}]
    assert (await w.c.get("/api/v1/posts/emoji", headers=auth(w.b))).json() == []


# --- check and test send ---


async def make_post(w, html="hello", **kw):
    return (await w.c.post("/api/v1/posts", json={"html": html, **kw}, headers=auth(w.a))).json()


async def test_check_post_against_account_and_group(world):
    w = world
    post = await make_post(w, f'<tg-emoji emoji-id="{EMOJI_ID}">😀</tg-emoji> see https://x.io')
    url = f"/api/v1/posts/{post['id']}/check"
    reg = (await w.c.post(url, json={"account_id": w.regular.id, "chat_id": w.group.id}, headers=auth(w.a))).json()
    assert reg["ok"] is False and reg["retryable"] is False
    assert [i["code"] for i in reg["content"]["issues"]] == ["PREMIUM_REQUIRED"]
    assert [i["code"] for i in reg["preflight"]["issues"]] == ["LINKS_FORBIDDEN"]  # the group forbids links
    prem = (await w.c.post(url, json={"account_id": w.premium.id, "chat_id": w.group.id}, headers=auth(w.a))).json()
    assert prem["content"]["ok"] is True and [i["code"] for i in prem["preflight"]["issues"]] == ["LINKS_FORBIDDEN"]

    plain = await make_post(w, "just text")
    ok = await w.c.post(f"/api/v1/posts/{plain['id']}/check", json={"account_id": w.regular.id, "chat_id": w.group.id},
                        headers=auth(w.a))  # fmt: skip
    assert ok.json() == {"ok": True, "retryable": False, "content": {"ok": True, "issues": []},
                         "preflight": {"ok": True, "issues": []}}  # fmt: skip


async def test_check_marks_problems_that_pass_by_themselves(world):
    w = world
    w.regular.paused_until = datetime(2999, 1, 1, tzinfo=UTC)
    w.regular.status = AccountStatus.PAUSED
    await w.db.commit()
    post = await make_post(w)
    r = await w.c.post(f"/api/v1/posts/{post['id']}/check", json={"account_id": w.regular.id, "chat_id": w.group.id},
                       headers=auth(w.a))  # fmt: skip
    body = r.json()
    assert [i["code"] for i in body["preflight"]["issues"]] == ["ACCOUNT_PAUSED"] and body["retryable"] is True


async def test_check_and_send_stay_inside_the_user(world):
    w = world
    post = await make_post(w)
    for path in ("check", "send"):
        for body in (
            {"account_id": w.other.id, "chat_id": w.group.id},  # someone else's account
            {"account_id": w.regular.id, "chat_id": 99999},  # not a chat of the account
        ):
            r = await w.c.post(f"/api/v1/posts/{post['id']}/{path}", json=body, headers=auth(w.a))
            assert r.status_code == 404, (path, body)
        theirs = await w.c.post(f"/api/v1/posts/{post['id']}/{path}", headers=auth(w.b),
                                json={"account_id": w.other.id, "chat_id": w.group.id})  # fmt: skip
        assert theirs.status_code == 404  # the post is not theirs
    assert w.pool.jobs == []


async def test_send_creates_a_publication_and_queues_it(world):
    w = world
    post = await make_post(w)
    r = await w.c.post(f"/api/v1/posts/{post['id']}/send", json={"account_id": w.regular.id, "chat_id": w.group.id},
                       headers=auth(w.a))  # fmt: skip
    assert r.status_code == 202, r.text
    pub = r.json()
    assert (pub["status"], pub["campaign_id"], pub["post_id"]) == ("pending", None, post["id"])
    function, args, job_id = w.pool.jobs[0][0], w.pool.jobs[0][1], w.pool.jobs[0][2]
    assert (function, args) == ("publish", (pub["id"],)) and job_id.startswith(f"publish:{pub['id']}:0:")
    got = await w.c.get(f"/api/v1/publications/{pub['id']}", headers=auth(w.a))
    assert got.status_code == 200 and got.json()["id"] == pub["id"]
    assert (await w.c.get(f"/api/v1/publications/{pub['id']}", headers=auth(w.b))).status_code == 404


async def test_send_refuses_dead_accounts_and_blocked_posts(world):
    w = world
    post = await make_post(w)
    url = f"/api/v1/posts/{post['id']}/send"
    dead = await w.c.post(url, json={"account_id": w.dead.id, "chat_id": w.group.id}, headers=auth(w.a))
    assert (dead.status_code, dead.json()["code"]) == (409, "ACCOUNT_NOT_ACTIVE")
    stored = await w.db.get(Post, post["id"])
    stored.is_blocked = True
    await w.db.commit()
    blocked = await w.c.post(url, json={"account_id": w.regular.id, "chat_id": w.group.id}, headers=auth(w.a))
    assert (blocked.status_code, blocked.json()["code"]) == (409, "POST_BLOCKED")
    assert w.pool.jobs == []


async def test_send_is_rate_limited(world):
    w = world
    post = await make_post(w)
    body = {"account_id": w.regular.id, "chat_id": w.group.id}
    for _ in range(60):
        assert (await w.c.post(f"/api/v1/posts/{post['id']}/send", json=body, headers=auth(w.a))).status_code == 202
    assert (await w.c.post(f"/api/v1/posts/{post['id']}/send", json=body, headers=auth(w.a))).status_code == 429


# --- Saved Messages ---


async def test_saved_list_and_import_are_queued_and_private(world):
    w = world
    r = await w.c.post("/api/v1/saved/lists", json={"account_id": w.regular.id}, headers=auth(w.a))
    assert r.status_code == 202 and r.json()["status"] == "pending"
    lid = r.json()["id"]
    assert w.pool.jobs[-1][:2] == ("saved_list", (lid,))
    assert (await w.c.get(f"/api/v1/saved/lists/{lid}", headers=auth(w.a))).json()["status"] == "pending"
    assert (await w.c.get(f"/api/v1/saved/lists/{lid}", headers=auth(w.b))).status_code == 404

    imp = await w.c.post("/api/v1/saved/imports", json={"account_id": w.regular.id, "message_id": 7}, headers=auth(w.a))
    assert imp.status_code == 202
    assert w.pool.jobs[-1][:2] == ("saved_import", (imp.json()["id"],))
    assert (await w.c.get(f"/api/v1/saved/imports/{imp.json()['id']}", headers=auth(w.b))).status_code == 404

    assert (
        await w.c.post("/api/v1/saved/lists", json={"account_id": w.other.id}, headers=auth(w.a))
    ).status_code == 404
    dead = await w.c.post("/api/v1/saved/lists", json={"account_id": w.dead.id}, headers=auth(w.a))
    assert (dead.status_code, dead.json()["code"]) == (409, "ACCOUNT_NOT_ACTIVE")


class _FakeClientPool:
    def __init__(self, error=None):
        self.error = error

    @contextlib.asynccontextmanager
    async def client(self, account, **kw):
        if self.error:
            raise self.error
        yield object()


def _session_factory(db):
    @contextlib.asynccontextmanager
    async def factory():
        yield db

    return factory


async def test_worker_saved_list_fills_the_result(world, monkeypatch):
    w = world
    store = ResultStore(w.redis)
    rid = await store.create("saved_list", w.a.id, account_id=w.regular.id)

    async def fake_list(client, limit):
        return [SavedItem(5, datetime(2026, 11, 7, 10, 0, tzinfo=UTC), "Hello", ["photo", "photo"])]

    monkeypatch.setattr(tg_worker, "list_saved", fake_list)
    monkeypatch.setattr(tg_worker, "SessionFactory", _session_factory(w.db))
    out = await tg_worker.saved_list({"pool": _FakeClientPool(), "redis": w.redis}, rid)
    assert out == "1 items"
    got = await w.c.get(f"/api/v1/saved/lists/{rid}", headers=auth(w.a))
    body = got.json()
    assert body["status"] == "done" and body["items"] == [
        {"message_id": 5, "date": "2026-11-07T10:00:00Z", "preview": "Hello", "media": ["photo", "photo"]}
    ]


async def test_worker_saved_list_reports_failures_with_a_code(world, monkeypatch):
    from telethon import errors as tg_errors

    w = world
    store = ResultStore(w.redis)
    rid = await store.create("saved_list", w.a.id, account_id=w.regular.id)
    monkeypatch.setattr(tg_worker, "SessionFactory", _session_factory(w.db))
    pool = _FakeClientPool(tg_errors.AuthKeyUnregisteredError(request=None))
    await tg_worker.saved_list({"pool": pool, "redis": w.redis}, rid)
    body = (await w.c.get(f"/api/v1/saved/lists/{rid}", headers=auth(w.a))).json()
    assert (body["status"], body["error_code"]) == ("failed", "SESSION_DEAD")


async def test_worker_saved_import_creates_the_post(world, monkeypatch):
    w = world
    store = ResultStore(w.redis)
    rid = await store.create("saved_import", w.a.id, account_id=w.regular.id, message_id=5, title="From Saved")

    async def fake_import(db, client, user_id, message_id, title=None):
        post = Post(user_id=user_id, title=title, text="imported", entities=[], media=[], source=PostSource.IMPORT)
        db.add(post)
        await db.flush()
        return post

    monkeypatch.setattr(tg_worker, "import_saved_message", fake_import)
    monkeypatch.setattr(tg_worker, "SessionFactory", _session_factory(w.db))
    await tg_worker.saved_import({"pool": _FakeClientPool(), "redis": w.redis}, rid)
    body = (await w.c.get(f"/api/v1/saved/imports/{rid}", headers=auth(w.a))).json()
    assert body["status"] == "done"
    post = await w.c.get(f"/api/v1/posts/{body['post_id']}", headers=auth(w.a))
    assert post.json()["source"] == "import" and post.json()["title"] == "From Saved"


async def test_worker_saved_import_reports_a_missing_message(world, monkeypatch):
    w = world
    store = ResultStore(w.redis)
    rid = await store.create("saved_import", w.a.id, account_id=w.regular.id, message_id=5)

    async def fake_import(db, client, user_id, message_id, title=None):
        raise ImportError_("Message 5 not found in Saved Messages")

    monkeypatch.setattr(tg_worker, "import_saved_message", fake_import)
    monkeypatch.setattr(tg_worker, "SessionFactory", _session_factory(w.db))
    await tg_worker.saved_import({"pool": _FakeClientPool(), "redis": w.redis}, rid)
    body = (await w.c.get(f"/api/v1/saved/imports/{rid}", headers=auth(w.a))).json()
    assert (body["status"], body["error_code"], body["post_id"]) == ("failed", "MESSAGE_NOT_FOUND", None)
    assert (await w.db.scalar(select(Post).where(Post.source == PostSource.IMPORT))) is None
