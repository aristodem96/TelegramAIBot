from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.api.v1.publications import message_url
from app.core import crypto
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import Campaign, Chat, Post, Publication, TgAccount, User
from app.models.enums import AccountStatus, ChatType, PublicationStatus

NOW = datetime.now(UTC).replace(microsecond=0)
S = PublicationStatus


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db):
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()

    def acct(user, i, **kw) -> TgAccount:
        return TgAccount(user_id=user.id, tg_user_id=i, session_enc=crypto.encrypt("S"), **kw)

    alice = acct(a, 1, first_name="Alice")
    dead = acct(a, 2, username="deadbob", status=AccountStatus.DEAD)
    mallory = acct(b, 3, first_name="Mallory")
    pub_chat = Chat(tg_chat_id=-1001234567890, type=ChatType.SUPERGROUP, title="Crypto Chat", username="cryptochat")
    private = Chat(tg_chat_id=-1009876543210, type=ChatType.SUPERGROUP, title="Private")
    channel = Chat(tg_chat_id=-1005555555555, type=ChatType.CHANNEL, title="News", username="newsch")
    basic = Chat(tg_chat_id=-4242, type=ChatType.GROUP, title="Basic")
    post = Post(user_id=a.id, title="Promo", text="Hello " + "x" * 300)
    foreign_post = Post(user_id=b.id, text="Secret")
    db.add_all([alice, dead, mallory, pub_chat, private, channel, basic, post, foreign_post])
    await db.flush()
    camp = Campaign(user_id=a.id, name="Spring")
    db.add(camp)
    await db.flush()

    def pub(user, account, chat, status, minutes, **kw) -> Publication:
        return Publication(
            user_id=user.id, account_id=account.id, chat_id=chat.id, post_id=(post if user is a else foreign_post).id,
            status=status, scheduled_at=NOW - timedelta(minutes=minutes), **kw,
        )  # fmt: skip

    sent = pub(a, alice, pub_chat, S.SENT, 1, tg_message_id=77, sent_at=NOW, campaign_id=camp.id)
    failed = pub(a, alice, private, S.FAILED, 2, error_code="CHAT_WRITE_FORBIDDEN", error_text="no rights", attempts=3)
    skipped = pub(a, alice, pub_chat, S.SKIPPED, 3, error_code="CAMPAIGN_PAUSED", campaign_id=camp.id)
    waiting = pub(a, alice, pub_chat, S.RETRY, 4, error_code="FLOOD_WAIT")
    comment = pub(a, alice, channel, S.SENT, 5, tg_message_id=501, reply_to_post_id=12, sent_at=NOW)
    on_dead = pub(a, dead, basic, S.FAILED, 6, error_code="ACCOUNT_DEAD")
    foreign = pub(b, mallory, pub_chat, S.FAILED, 7, error_code="CHAT_WRITE_FORBIDDEN")
    db.add_all([sent, failed, skipped, waiting, comment, on_dead, foreign])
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
            dict(c=client, a=a, b=b, alice=alice, dead=dead, camp=camp, post=post, db=db, sent=sent, failed=failed,
                 skipped=skipped, waiting=waiting, comment=comment, on_dead=on_dead, foreign=foreign),
        )  # fmt: skip


async def ids(w, **params):
    r = await w.c.get("/api/v1/publications", params=params, headers=auth(w.a))
    assert r.status_code == 200, r.text
    return [x["id"] for x in r.json()["items"]]


async def test_lists_own_sends_newest_first_with_names(world):
    w = world
    r = await w.c.get("/api/v1/publications", headers=auth(w.a))
    body = r.json()
    assert body["total"] == 6
    assert [x["id"] for x in body["items"]] == [
        w.sent.id,
        w.failed.id,
        w.skipped.id,
        w.waiting.id,
        w.comment.id,
        w.on_dead.id,
    ]
    first = body["items"][0]
    assert (first["account_name"], first["chat_title"], first["campaign_name"], first["post_title"]) == (
        "Alice", "Crypto Chat", "Spring", "Promo",
    )  # fmt: skip
    assert len(first["post_preview"]) == 140
    assert (await w.c.get("/api/v1/publications")).status_code == 401


async def test_filters(world):
    w = world
    assert await ids(w, status=["failed"]) == [w.failed.id, w.on_dead.id]
    assert await ids(w, status=["sent", "retry"]) == [w.sent.id, w.waiting.id, w.comment.id]
    assert await ids(w, campaign_id=[w.camp.id]) == [w.sent.id, w.skipped.id]
    assert await ids(w, account_id=[w.dead.id]) == [w.on_dead.id]
    assert await ids(w, error_code="FLOOD_WAIT") == [w.waiting.id]
    assert await ids(w, q="PRIV") == [w.failed.id]
    assert await ids(w, q="newsch") == [w.comment.id]
    assert await ids(w, chat_id=w.failed.chat_id) == [w.failed.id]
    assert await ids(w, post_id=w.post.id, limit=2) == [w.sent.id, w.failed.id]
    assert await ids(w, limit=2, offset=4) == [w.comment.id, w.on_dead.id]


async def test_period_filter_uses_planned_time(world):
    w = world
    since = (NOW - timedelta(minutes=2, seconds=30)).isoformat()
    until = (NOW - timedelta(minutes=1, seconds=30)).isoformat()
    assert await ids(w, date_from=since) == [w.sent.id, w.failed.id]
    assert await ids(w, date_to=until) == [w.failed.id, w.skipped.id, w.waiting.id, w.comment.id, w.on_dead.id]


async def test_foreign_filters_never_leak_another_users_sends(world):
    w = world
    assert w.foreign.id not in await ids(w)
    assert await ids(w, account_id=[w.foreign.account_id]) == []


async def test_row_flags_and_links(world):
    w = world
    items = {x["id"]: x for x in (await w.c.get("/api/v1/publications", headers=auth(w.a))).json()["items"]}
    assert items[w.sent.id]["message_url"] == "https://t.me/cryptochat/77"
    assert items[w.sent.id]["can_retry"] is False
    assert items[w.failed.id]["can_retry"] is True and items[w.failed.id]["message_url"] is None
    assert items[w.skipped.id]["can_retry"] is True
    assert items[w.waiting.id]["can_retry"] is False  # the worker retries it by itself
    assert items[w.comment.id]["is_comment"] is True
    assert items[w.comment.id]["message_url"] == "https://t.me/newsch/12?comment=501"


def test_message_links():
    private = Chat(tg_chat_id=-1009876543210, type=ChatType.SUPERGROUP, title="P")
    basic = Chat(tg_chat_id=-4242, type=ChatType.GROUP, title="B")
    assert message_url(private, 5, None) == "https://t.me/c/9876543210/5"
    assert message_url(basic, 5, None) is None  # basic groups have no links
    assert message_url(private, None, None) is None


async def test_summary_counts_by_status_and_lists_errors(world):
    w = world
    r = await w.c.get("/api/v1/publications/summary", headers=auth(w.a))
    assert r.status_code == 200
    body = r.json()
    counts = {x["status"]: x["count"] for x in body["by_status"]}
    assert counts == {"pending": 0, "sent": 2, "failed": 2, "skipped": 1, "retry": 1}
    assert {e["code"] for e in body["errors"]} == {
        "CHAT_WRITE_FORBIDDEN",
        "CAMPAIGN_PAUSED",
        "FLOOD_WAIT",
        "ACCOUNT_DEAD",
    }

    narrowed = (
        await w.c.get("/api/v1/publications/summary", params={"account_id": [w.dead.id]}, headers=auth(w.a))
    ).json()
    assert {x["status"]: x["count"] for x in narrowed["by_status"]}["failed"] == 1
    assert [e["code"] for e in narrowed["errors"]] == ["ACCOUNT_DEAD"]
    by_status = (
        await w.c.get("/api/v1/publications/summary", params={"status": ["skipped"]}, headers=auth(w.a))
    ).json()
    assert [e["code"] for e in by_status["errors"]] == ["CAMPAIGN_PAUSED"]


async def test_retry_queues_failed_and_skipped_and_explains_the_rest(world):
    w = world
    ask = [w.failed.id, w.skipped.id, w.sent.id, w.on_dead.id, w.foreign.id, 999999, w.failed.id]
    r = await w.c.post("/api/v1/publications/retry", json={"ids": ask}, headers=auth(w.a))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["done"] == [w.failed.id, w.skipped.id]
    assert {(s["id"], s["code"]) for s in body["skipped"]} == {
        (w.sent.id, "PUBLICATION_NOT_RETRYABLE"),
        (w.on_dead.id, "ACCOUNT_NOT_ACTIVE"),
        (w.foreign.id, "NOT_FOUND"),  # someone else's send looks like a missing one
        (999999, "NOT_FOUND"),
    }
    await w.db.refresh(w.failed)
    assert w.failed.status == S.PENDING and w.failed.error_code is None and w.failed.attempts == 0
    await w.db.refresh(w.foreign)
    assert w.foreign.status == S.FAILED  # untouched


async def test_retry_validates_the_request(world):
    w = world
    assert (await w.c.post("/api/v1/publications/retry", json={"ids": []}, headers=auth(w.a))).status_code == 422
    assert (await w.c.post("/api/v1/publications/retry", json={"ids": [1]})).status_code == 401


async def test_premium_filter(world):
    w = world
    assert await ids(w, premium="false") == [
        w.sent.id,
        w.failed.id,
        w.skipped.id,
        w.waiting.id,
        w.comment.id,
        w.on_dead.id,
    ]
    assert await ids(w, premium="true") == []
    w.alice.is_premium = True
    await w.db.commit()
    assert await ids(w, premium="true") == [w.sent.id, w.failed.id, w.skipped.id, w.waiting.id, w.comment.id]
    r = await w.c.get("/api/v1/publications/summary", params={"premium": "true"}, headers=auth(w.a))
    assert {s["status"]: s["count"] for s in r.json()["by_status"]}["failed"] == 1
    assert [e["code"] for e in r.json()["errors"]] == ["CAMPAIGN_PAUSED", "CHAT_WRITE_FORBIDDEN", "FLOOD_WAIT"]
