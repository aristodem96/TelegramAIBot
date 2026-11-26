from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.core import crypto
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import (
    AccountChat,
    AccountEvent,
    Campaign,
    CampaignAccount,
    CampaignPost,
    Chat,
    Post,
    Problem,
    Publication,
    TgAccount,
    User,
)
from app.models.enums import (
    AccountEventType,
    AccountStatus,
    CampaignStatus,
    ChatType,
    ProblemSeverity,
    ProblemType,
    PublicationStatus,
)
from app.services.analytics.problems import reconcile

T = ProblemType
NOW = datetime(2026, 3, 10, 12, tzinfo=UTC)


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


@pytest.fixture
async def world(db):
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()

    def acct(user, i, **kw) -> TgAccount:
        return TgAccount(user_id=user.id, tg_user_id=i, session_enc=crypto.encrypt("S"), first_name=f"Acc{i}", **kw)

    dead = acct(a, 1, status=AccountStatus.DEAD)
    flooded = acct(a, 2, status=AccountStatus.PAUSED, last_error="PEER_FLOOD")
    banned = acct(a, 3)
    plain = acct(a, 4)  # no Premium
    lost = acct(a, 5)  # lost Premium
    foreign = acct(b, 6, status=AccountStatus.DEAD)
    chat = Chat(tg_chat_id=-1001, type=ChatType.SUPERGROUP, title="Crypto Chat")
    other = Chat(tg_chat_id=-1002, type=ChatType.SUPERGROUP, title="Other")
    premium_post = Post(user_id=a.id, text="x", has_premium_content=True, premium_fallback=False)
    db.add_all([dead, flooded, banned, plain, lost, foreign, chat, other, premium_post])
    await db.flush()
    link = AccountChat(account_id=banned.id, chat_id=chat.id, write_forbidden_errors=2)
    db.add(link)
    camp = Campaign(user_id=a.id, name="Spring", status=CampaignStatus.ACTIVE)
    db.add(camp)
    await db.flush()
    db.add_all(
        [
            CampaignPost(campaign_id=camp.id, post_id=premium_post.id),
            CampaignAccount(campaign_id=camp.id, account_id=plain.id),
            CampaignAccount(campaign_id=camp.id, account_id=lost.id),
            AccountEvent(
                account_id=lost.id,
                type=AccountEventType.PREMIUM_CHANGED,
                data={"is_premium": True},
                created_at=NOW - timedelta(days=5),
            ),  # fmt: skip
            AccountEvent(
                account_id=lost.id,
                type=AccountEventType.PREMIUM_CHANGED,
                data={"is_premium": False},
                created_at=NOW - timedelta(days=1),
            ),  # fmt: skip
        ]
    )
    for i in range(3):  # three FloodWaits in a day on `flooded`
        db.add(AccountEvent(account_id=flooded.id, type=AccountEventType.FLOOD_WAIT, data={"seconds": 60},
                            created_at=NOW - timedelta(hours=i + 1)))  # fmt: skip
    # The last 5 finished sends of the campaign all failed; two of them are media refusals.
    for i in range(5):
        code = "MEDIA_FORBIDDEN" if i < 2 else "CHAT_WRITE_FORBIDDEN"
        db.add(
            Publication(
                user_id=a.id, account_id=plain.id, chat_id=chat.id, post_id=premium_post.id, campaign_id=camp.id,
                status=PublicationStatus.FAILED, scheduled_at=NOW - timedelta(minutes=i + 1), error_code=code,
            )
        )  # fmt: skip
    await db.commit()

    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield type("W", (), dict(c=client, a=a, b=b, db=db, dead=dead, flooded=flooded, banned=banned, plain=plain,
                                 lost=lost, camp=camp, chat=chat, link=link, post=premium_post))  # fmt: skip


async def open_problems(db):
    return {p.key: p for p in await db.scalars(select(Problem).where(Problem.resolved_at.is_(None)))}


async def test_scan_opens_every_kind_of_problem(world):
    w = world
    opened, resolved = await reconcile(w.db, NOW)
    await w.db.commit()
    assert resolved == 0
    kinds = sorted((p.type, p.account_id, p.chat_id, p.campaign_id) for p in (await open_problems(w.db)).values())
    expected = sorted(
        [
            (T.ACCOUNT_DEAD, w.dead.id, None, None),
            (T.ACCOUNT_DEAD, 6, None, None),  # the other user's account is a problem of that user
            (T.PEER_FLOOD, w.flooded.id, None, None),
            (T.FLOOD_WAIT_FREQUENT, w.flooded.id, None, None),
            (T.CHAT_ACCESS_LOST, w.banned.id, w.chat.id, None),
            (T.CHAT_MEDIA_FORBIDDEN, w.plain.id, w.chat.id, None),
            (T.CAMPAIGN_ERROR_STREAK, None, None, w.camp.id),
            (T.PREMIUM_MISMATCH, w.plain.id, None, w.camp.id),
            (T.PREMIUM_LOST, w.lost.id, None, w.camp.id),
        ],
        key=lambda x: (x[0].value, x[1] or 0, x[2] or 0, x[3] or 0),
    )
    got = sorted(kinds, key=lambda x: (x[0].value, x[1] or 0, x[2] or 0, x[3] or 0))
    assert got == expected
    assert opened == len(expected)
    by_type = {p.type: p for p in (await open_problems(w.db)).values()}
    assert by_type[T.CHAT_MEDIA_FORBIDDEN].details["count"] == 2
    assert by_type[T.CAMPAIGN_ERROR_STREAK].severity == ProblemSeverity.SERIOUS
    assert by_type[T.PEER_FLOOD].severity == ProblemSeverity.CRITICAL


async def test_scan_is_idempotent_and_closes_what_is_gone(world):
    w = world
    await reconcile(w.db, NOW)
    await w.db.commit()
    first = {p.key: p.id for p in (await open_problems(w.db)).values()}
    later = NOW + timedelta(minutes=5)
    assert await reconcile(w.db, later) == (0, 0)  # nothing changed: nothing opened, nothing closed
    await w.db.commit()
    assert {p.key: p.id for p in (await open_problems(w.db)).values()} == first
    assert all(p.last_seen_at == later for p in (await open_problems(w.db)).values())

    w.dead.status = AccountStatus.ACTIVE  # the user reconnected the account
    w.link.is_excluded = True  # and excluded the chat
    await w.db.commit()
    assert await reconcile(w.db, later + timedelta(minutes=5)) == (0, 2)
    await w.db.commit()
    closed = list(await w.db.scalars(select(Problem).where(Problem.resolved_at.is_not(None))))
    assert {p.type for p in closed} == {T.ACCOUNT_DEAD, T.CHAT_ACCESS_LOST}
    assert all(p.resolution == "auto" for p in closed)

    # the same problem coming back opens a new row, the old one stays as history
    w.dead.status = AccountStatus.DEAD
    await w.db.commit()
    assert await reconcile(w.db, later + timedelta(minutes=10)) == (1, 0)
    await w.db.commit()
    assert (
        len(list(await w.db.scalars(select(Problem).where(Problem.type == T.ACCOUNT_DEAD, Problem.user_id == w.a.id))))
        == 2
    )


async def test_old_media_errors_and_a_short_streak_are_not_problems(world):
    w = world
    await w.db.execute(Publication.__table__.update().values(scheduled_at=NOW - timedelta(days=3)))
    await w.db.commit()
    await reconcile(w.db, NOW)
    types = {p.type for p in (await open_problems(w.db)).values()}
    assert T.CHAT_MEDIA_FORBIDDEN not in types  # older than 24 h
    assert T.CAMPAIGN_ERROR_STREAK in types  # the streak counts the latest sends whenever they were
    w.post.premium_fallback = True  # plain-emoji fallback: Premium posts are fine for accounts without Premium
    await w.db.commit()
    await reconcile(w.db, NOW)
    assert not {T.PREMIUM_LOST, T.PREMIUM_MISMATCH} & {p.type for p in (await open_problems(w.db)).values()}


async def test_api_lists_own_problems_most_critical_first(world):
    w = world
    await reconcile(w.db, NOW)
    await w.db.commit()
    r = await w.c.get("/api/v1/problems", headers=auth(w.a))
    assert r.status_code == 200
    items = r.json()
    assert len(items) == 8  # the other user's dead account is not here
    order = [i["severity"] for i in items]
    assert order == sorted(order, key=["critical", "serious", "warning"].index)
    media = next(i for i in items if i["type"] == "chat_media_forbidden")
    assert (media["account_name"], media["chat_title"], media["details"]["count"]) == ("Acc4", "Crypto Chat", 2)
    camp = next(i for i in items if i["type"] == "campaign_error_streak")
    assert camp["campaign_name"] == "Spring"
    only = await w.c.get("/api/v1/problems", params={"severity": ["warning"]}, headers=auth(w.a))
    assert [i["type"] for i in only.json()] == ["flood_wait_frequent"]
    s = await w.c.get("/api/v1/problems/summary", headers=auth(w.a))
    assert s.json() == {"critical": 2, "serious": 5, "warning": 1, "total": 8}
    assert (await w.c.get("/api/v1/problems/summary", headers=auth(w.b))).json()["total"] == 1
    assert (await w.c.get("/api/v1/problems")).status_code == 401


async def test_hidden_problems_are_not_shown_until_they_come_back(world):
    """The user hides a problem (owner's decision 2026-11-10): it leaves the list and the badge, the scan keeps it open
    while the cause lasts; once the cause goes and comes back, it is shown again."""
    w = world
    await reconcile(w.db, NOW)
    await w.db.commit()
    items = (await w.c.get("/api/v1/problems", headers=auth(w.a))).json()
    dead = next(i for i in items if i["type"] == "account_dead")
    assert (await w.c.post(f"/api/v1/problems/{dead['id']}/dismiss", headers=auth(w.a))).status_code == 204
    assert dead["id"] not in [i["id"] for i in (await w.c.get("/api/v1/problems", headers=auth(w.a))).json()]
    assert (await w.c.get("/api/v1/problems/summary", headers=auth(w.a))).json()["total"] == 7

    assert await reconcile(w.db, NOW + timedelta(minutes=5)) == (0, 0)  # still open, still hidden
    await w.db.commit()
    assert (await w.c.get("/api/v1/problems/summary", headers=auth(w.a))).json()["total"] == 7

    other = (await w.c.get("/api/v1/problems", headers=auth(w.b))).json()[0]
    assert (await w.c.post(f"/api/v1/problems/{other['id']}/dismiss", headers=auth(w.a))).status_code == 404

    w.dead.status = AccountStatus.ACTIVE
    await w.db.commit()
    await reconcile(w.db, NOW + timedelta(minutes=10))
    w.dead.status = AccountStatus.DEAD
    await w.db.commit()
    await reconcile(w.db, NOW + timedelta(minutes=15))
    await w.db.commit()
    back = [i for i in (await w.c.get("/api/v1/problems", headers=auth(w.a))).json() if i["type"] == "account_dead"]
    assert len(back) == 1 and back[0]["id"] != dead["id"]  # a new row, shown again

    assert (await w.c.post("/api/v1/problems/dismiss-all", headers=auth(w.a))).status_code == 204
    assert (await w.c.get("/api/v1/problems/summary", headers=auth(w.a))).json()["total"] == 0
    assert (await w.c.get("/api/v1/problems/summary", headers=auth(w.b))).json()["total"] == 1  # only own ones


async def test_an_account_without_connection_is_a_problem_until_it_connects(world):
    w = world
    w.banned.last_error = "NO_CONNECTION"  # the worker could not reach Telegram (a dead proxy)
    await w.db.commit()
    await reconcile(w.db, NOW)
    await w.db.commit()
    found = [p for p in (await open_problems(w.db)).values() if p.type == T.ACCOUNT_NO_CONNECTION]
    assert [(p.account_id, p.severity) for p in found] == [(w.banned.id, ProblemSeverity.CRITICAL)]

    w.banned.last_error = None  # a connection worked again
    await w.db.commit()
    await reconcile(w.db, NOW + timedelta(minutes=5))
    await w.db.commit()
    assert not [p for p in (await open_problems(w.db)).values() if p.type == T.ACCOUNT_NO_CONNECTION]
