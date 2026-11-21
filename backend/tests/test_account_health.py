"""Account health rating (ADR-063): the expert model, daily snapshots, labels 7 days later, the API."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import AccountEvent, AccountHealthDay, Chat, Post, Publication, TgAccount, User
from app.models.enums import AccountEventType, AccountStatus, ChatType, PublicationStatus
from app.services.health import snapshots
from app.services.health.model import EXPERT, rating_of, reasons, transform

from tests.test_auth import api  # isort: skip  # noqa: F401
from tests.test_telegram_login import bearer  # isort: skip

# ruff: noqa: F811

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


def rate(**raw) -> int:
    return rating_of(EXPERT.risk(transform(raw)))


def test_the_expert_model_reads_like_the_known_limits() -> None:
    calm_old = rate(days_in_service=120, dialogs_7d=40, premium=1, has_username=1, has_photo=1, has_bio=1)
    busy_new = rate(days_in_service=2, sends_1d=60, sends_7d=200, joins_1d=20)
    just_hit = rate(days_in_service=60, days_since_incident=1, incidents_90d=1)
    assert calm_old >= rate(days_in_service=60) > busy_new and calm_old >= 85
    assert just_hit < 70  # a fresh PeerFlood / spam block alone puts an account into the risk zone
    why = reasons(EXPERT, transform({"days_in_service": 60, "days_since_incident": 1, "incidents_90d": 1}))
    assert why[0]["factor"] == "recent_incident" and why[0]["points"] < 0  # the biggest cost first
    assert any(r["factor"] == "service_age" and r["points"] > 0 for r in why)  # what helps is said too


async def world(db):
    user = User(email="health@x.io")
    db.add(user)
    await db.flush()
    busy, calm, dead = (TgAccount(user_id=user.id, tg_user_id=i, session_enc="x", status=AccountStatus.ACTIVE,
                                  username=f"acc{i}", created_at=NOW - timedelta(days=d))
                        for i, d in ((1, 3), (2, 200), (3, 50)))  # fmt: skip
    dead.status = AccountStatus.DEAD
    chat = Chat(tg_chat_id=-900, type=ChatType.SUPERGROUP, title="g")
    post = Post(user_id=user.id, text="hi")
    db.add_all([busy, calm, dead, chat, post])
    await db.flush()
    for i in range(40):  # the young account sends a lot today
        at = NOW - timedelta(minutes=10 * i)
        db.add(Publication(user_id=user.id, account_id=busy.id, chat_id=chat.id, post_id=post.id, scheduled_at=at,
                           sent_at=at, status=PublicationStatus.SENT))  # fmt: skip
    db.add(AccountEvent(account_id=busy.id, type=AccountEventType.FLOOD_WAIT, data={"code": "PEER_FLOOD", "seconds": 0},
                        created_at=NOW - timedelta(days=2)))  # fmt: skip
    await db.commit()
    return user, busy, calm, dead


async def test_snapshots_rate_the_accounts_and_keep_one_per_day(db) -> None:
    _, busy, calm, dead = await world(db)
    assert await snapshots.take_snapshots(db, NOW) == 2  # the dead one is not a snapshot
    await snapshots.take_snapshots(db, NOW + timedelta(hours=3))  # later the same day: replaces
    await db.commit()
    await db.refresh(dead)
    rows = list(await db.scalars(select(AccountHealthDay)))
    assert len(rows) == 2 and {r.model_version for r in rows} == {"expert-1"}
    assert busy.health_rating < calm.health_rating and dead.health_rating == 0
    raw = next(r.features for r in rows if r.account_id == busy.id)
    assert raw["sends_1d"] == 40 and raw["incidents_90d"] == 1 and raw["days_since_incident"] == 2
    assert busy.health_reasons[0]["points"] < 0


async def test_a_snapshot_learns_what_came_in_the_week_after(db) -> None:
    _, busy, calm, _ = await world(db)
    day = (NOW - timedelta(days=10)).date()
    db.add_all([AccountHealthDay(account_id=a.id, day=day, features={}, risk=0.1, rating=90, model_version="t")
                for a in (busy, calm)])  # fmt: skip
    db.add(AccountHealthDay(account_id=calm.id, day=(NOW - timedelta(days=3)).date(), features={}, risk=0.1,
                            rating=90, model_version="t"))  # fmt: skip
    db.add(AccountEvent(account_id=busy.id, type=AccountEventType.SPAM_CHECK, data={"status": "limited"},
                        created_at=NOW - timedelta(days=6)))  # fmt: skip
    await db.commit()
    assert await snapshots.label_snapshots(db, NOW) == 2  # the 3-day-old one waits for its week
    labels = {(r.account_id, r.day): r.label for r in await db.scalars(select(AccountHealthDay))}
    assert labels[(busy.id, day)] is True and labels[(calm.id, day)] is False
    assert labels[(calm.id, (NOW - timedelta(days=3)).date())] is None


async def test_the_api_shows_the_rating_and_sorts_by_it(db, api) -> None:
    user, busy, calm, _ = await world(db)
    await snapshots.take_snapshots(db, datetime.now(UTC))
    await db.commit()
    who = type("U", (), {"id": user.id, "role": user.role})
    r = await api.get(f"/api/v1/accounts/{busy.id}/health", headers=bearer(who))
    body = r.json()
    assert (
        r.status_code == 200
        and body["rating"] == busy.health_rating
        and body["zone"] in ("risk", "critical", "healthy")
    )
    assert body["history"] and body["model"]["learned"] is False and body["model"]["incidents_needed"] == 30
    listed = await api.get("/api/v1/accounts", params={"sort": "health"}, headers=bearer(who))
    ratings = [a["health_rating"] for a in listed.json()["items"]]
    assert ratings[0] == 0 and ratings == sorted(ratings)  # the weakest first
