from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import select

from app.api.deps import get_throttle
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import AuditLog, Post, Publication, StopWord, User
from app.models.enums import PublicationStatus, StopWordKind, UserRole
from app.services.ai.generator import check_variant
from app.services.auth import Throttle
from app.services.moderation.stopwords import (
    Hit,
    StopWordError,
    StopWordFound,
    ensure_clean,
    find_hit,
    flag_variants,
    normalize,
)
from app.services.posting.posts import create_post, update_post
from app.services.telegram.publisher import Publisher

from tests.test_auth import FakeCounter  # isort: skip
from tests.test_planner import seed  # isort: skip

W, D = StopWordKind.WORD, StopWordKind.DOMAIN
NOW = datetime.now(UTC)


def hit(text, *words, entities=()):
    found = find_hit(text, list(entities), [Hit(k, p) for k, p in words])
    return found.pattern if found else None


# ---- matching ----


def test_words_match_whole_and_without_case():
    assert hit("Buy SPAM now", (W, "spam")) == "spam"
    assert hit("spammer", (W, "spam")) is None  # not a part of another word
    assert hit("anti-spam rules", (W, "spam")) == "spam"  # a hyphen is a boundary
    assert hit("class action", (W, "ass")) is None
    assert hit("Купуй КРИПТУ тут", (W, "крипту")) == "крипту"  # Cyrillic and case
    assert hit("криптуй", (W, "крипту")) is None


def test_phrases_ignore_extra_spaces_and_line_breaks():
    assert hit("get  rich\nquick today", (W, "get rich quick")) == "get rich quick"
    assert hit("get rich", (W, "get rich quick")) is None


def test_domains_match_links_and_subdomains_but_not_look_alikes():
    bad = (D, "scam.io")
    assert hit("see https://scam.io/win", bad) == "scam.io"
    assert hit("see www.scam.io", bad) == "scam.io"
    assert hit("go to shop.scam.io now", bad) == "scam.io"
    assert hit("notscam.io is fine", bad) is None
    assert hit("scam.io.example.com", bad) is None
    link = [{"type": "text_url", "offset": 0, "length": 4, "url": "https://WWW.Scam.IO/x"}]
    assert hit("click", bad, entities=link) == "scam.io"  # a hidden link behind a text
    assert hit("click", bad, entities=[{"type": "text_url", "offset": 0, "length": 5, "url": "https://ok.org"}]) is None


def test_a_domain_is_not_matched_as_a_word_and_the_first_hit_wins():
    assert hit("scam.io", (W, "scam")) == "scam"  # as a word it is there ("scam" . "io")
    assert hit("a b scam.io", (W, "zzz"), (D, "scam.io")) == "scam.io"
    assert hit("", (W, "x1")) is None


def test_normalize():
    assert normalize(W, "  Get   RICH ") == "get rich"
    assert normalize(D, "https://WWW.Scam.io/path?x=1") == "scam.io"
    assert normalize(D, "scam.io") == "scam.io"
    for kind, raw in ((D, "nodots"), (D, "http://"), (D, "a b.com"), (W, "x"), (W, "   ")):
        with pytest.raises(StopWordError):
            normalize(kind, raw)


# ---- where it applies ----


async def add_words(db, *items):
    for kind, pattern in items:
        db.add(StopWord(kind=kind, pattern=pattern))
    await db.flush()


async def test_a_post_with_a_stop_word_is_not_saved_or_edited(db):
    user = User(email="u@x.io")
    db.add(user)
    await db.flush()
    await add_words(db, (W, "casino"), (D, "scam.io"))
    ok = await create_post(db, user.id, "<b>Hello</b> world")
    for html in ("Best <i>Casino</i> ever", 'Read <a href="https://scam.io/x">this</a>'):
        with pytest.raises(StopWordFound) as err:
            await create_post(db, user.id, html)
        assert err.value.code == "STOP_WORD" and set(err.value.params) == {"word", "kind"}
    with pytest.raises(StopWordFound):
        await update_post(db, ok, html="join the casino")
    assert ok.text == "Hello world"  # unchanged
    await update_post(db, ok, title="Only the title changes")  # not re-checked, the text is untouched
    await ensure_clean(db, "clean", [])


async def test_ai_variants_with_a_stop_word_are_not_ok(db):
    await add_words(db, (W, "casino"))
    good, bad = check_variant("Nice <b>coffee</b>", False), check_variant("Visit the casino", False)
    broken = check_variant("<i>oops", False)  # not parsed: nothing to check
    await flag_variants(db, [good, bad, broken])
    assert good.ok and not bad.ok
    assert [i.code for i in bad.validation.errors] == ["STOP_WORD"] and bad.validation.errors[0].params[
        "word"
    ] == "casino"
    assert broken.validation is None


async def test_an_empty_list_changes_nothing(db):
    variant = check_variant("Anything", False)
    await flag_variants(db, [variant])
    assert variant.ok


async def test_a_post_saved_earlier_is_skipped_at_send_time(db):
    camp, (a1, _), (g, _), (p1, _) = await seed(db)
    p1.text = "Win at the casino today"
    pub = Publication(user_id=camp.user_id, account_id=a1.id, chat_id=g.id, post_id=p1.id, campaign_id=camp.id,
                      status=PublicationStatus.PENDING, scheduled_at=NOW)  # fmt: skip
    db.add(pub)
    await db.commit()
    await add_words(db, (W, "casino"))
    await db.commit()
    outcome = await Publisher(db).publish(pub.id)  # never reaches Telegram
    assert (outcome.status, outcome.code) == (PublicationStatus.SKIPPED, "STOP_WORD")
    await db.refresh(pub)
    assert pub.status == PublicationStatus.SKIPPED and "casino" in pub.error_text


# ---- the admin API ----


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db):
    admin = User(email="admin@x.io", role=UserRole.ADMIN)
    user = User(email="user@x.io", role=UserRole.USER)
    db.add_all([admin, user])
    await db.commit()
    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_throttle] = lambda: Throttle(FakeCounter())
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type("W", (), dict(c=client, db=db, admin=admin, user=user))


async def test_admins_manage_the_list_and_everything_is_logged(world):
    w = world
    assert (await w.c.get("/api/v1/admin/stop-words", headers=auth(w.user))).status_code == 403
    r = await w.c.post(
        "/api/v1/admin/stop-words",
        json={"kind": "word", "pattern": "  Free   Money ", "note": "scam"},
        headers=auth(w.admin),
    )
    assert r.status_code == 201, r.text
    word = r.json()
    assert (word["pattern"], word["kind"], word["note"], word["created_by_email"]) == (
        "free money",
        "word",
        "scam",
        "admin@x.io",
    )
    r = await w.c.post(
        "/api/v1/admin/stop-words", json={"kind": "domain", "pattern": "https://www.Scam.io/x"}, headers=auth(w.admin)
    )
    assert r.json()["pattern"] == "scam.io"
    listed = (await w.c.get("/api/v1/admin/stop-words", headers=auth(w.admin))).json()
    assert [x["pattern"] for x in listed] == ["scam.io", "free money"]  # the newest first

    dup = await w.c.post(
        "/api/v1/admin/stop-words", json={"kind": "word", "pattern": "FREE money"}, headers=auth(w.admin)
    )
    assert (dup.status_code, dup.json()["code"]) == (409, "STOP_WORD_EXISTS")
    bad = await w.c.post(
        "/api/v1/admin/stop-words", json={"kind": "domain", "pattern": "nodots"}, headers=auth(w.admin)
    )
    assert (bad.status_code, bad.json()["code"]) == (422, "INVALID_STOP_WORD")

    assert (await w.c.delete(f"/api/v1/admin/stop-words/{word['id']}", headers=auth(w.admin))).status_code == 204
    assert (await w.c.delete(f"/api/v1/admin/stop-words/{word['id']}", headers=auth(w.admin))).status_code == 404
    actions = [e.action for e in await w.db.scalars(select(AuditLog).order_by(AuditLog.id))]
    assert actions == ["admin.stop_word.add", "admin.stop_word.add", "admin.stop_word.remove"]


async def test_the_test_tool_and_the_editor_check_use_the_same_list(world):
    w = world
    await w.c.post("/api/v1/admin/stop-words", json={"kind": "word", "pattern": "casino"}, headers=auth(w.admin))
    r = await w.c.post("/api/v1/admin/stop-words/test", json={"html": "Play <b>Casino</b>"}, headers=auth(w.admin))
    assert r.json() == {"hit": {"kind": "word", "pattern": "casino"}}
    assert (await w.c.post("/api/v1/admin/stop-words/test", json={"html": "Coffee"}, headers=auth(w.admin))).json() == {
        "hit": None
    }
    assert (
        await w.c.post("/api/v1/admin/stop-words/test", json={"html": "<b>x"}, headers=auth(w.admin))
    ).status_code == 422

    # the user's editor sees the problem while typing, and cannot save the post
    check = await w.c.post("/api/v1/posts/validate", json={"html": "Play casino"}, headers=auth(w.user))
    assert check.status_code == 200, check.text
    for level in ("regular", "premium"):
        issues = check.json()[level]["issues"]
        assert any(i["code"] == "STOP_WORD" and i["params"]["word"] == "casino" for i in issues)
        assert check.json()[level]["ok"] is False
    saved = await w.c.post("/api/v1/posts", json={"html": "Play casino"}, headers=auth(w.user))
    assert (saved.status_code, saved.json()["code"]) == (422, "STOP_WORD")
    assert saved.json()["params"] == {"word": "casino", "kind": "word"}
    assert list(await w.db.scalars(select(Post))) == []
    clean = await w.c.post("/api/v1/posts", json={"html": "Play chess"}, headers=auth(w.user))
    assert clean.status_code == 201


async def test_ai_campaign_posts_with_a_stop_word_are_dropped(db):
    from app.services.posting import ai_campaign
    from tests.test_ai_campaign import ai_seed
    from tests.test_ai_generator import fake_client

    camp, *_ = await ai_seed(db)
    await add_words(db, (W, "casino"))
    created = await ai_campaign.generate_campaign_posts(
        db, camp, client=fake_client(["<b>One</b>", "Best casino promo"])
    )
    assert created == 1
    (post,) = await ai_campaign.pending_posts(db, camp.id)
    assert post.text == "One"
