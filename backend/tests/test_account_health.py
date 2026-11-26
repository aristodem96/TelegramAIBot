"""Account health rating (ADR-063): the expert model, daily snapshots, labels 7 days later, the API."""

from datetime import UTC, date, datetime, timedelta

import pytest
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


# ---- stage 2: learning from the labelled days ----


def test_fit_logistic_finds_the_signs_and_auc_measures_ranking() -> None:
    import random

    from app.services.health import training

    rng = random.Random(1)
    rows, labels = [], []
    for _ in range(600):
        x = {f: rng.random() for f in training.FEATURES}
        z = -2 + 3 * x["sends_1d"] - 2 * x["dialogs_7d"]
        rows.append(x)
        labels.append(rng.random() < 1 / (1 + 2.718281828**-z))
    fitted = training.fit_logistic(rows, labels)
    assert fitted.weights["sends_1d"] > 1.5 and fitted.weights["dialogs_7d"] < -1.0
    assert abs(fitted.weights["premium"]) < 0.8  # noise stays small
    assert training.auc([0.1, 0.4, 0.35, 0.8], [False, False, True, True]) == 0.75
    assert training.auc([0.5, 0.5], [True, False]) == 0.5


async def labelled_world(db, n_accounts=20, days=30):
    """Days where Premium accounts get blocked: the opposite of what the expert weights say. A model that learns
    beats them on the newest days."""
    user = User(email="learn@x.io")
    db.add(user)
    await db.flush()
    accounts = [TgAccount(user_id=user.id, tg_user_id=1000 + i, session_enc="x", status=AccountStatus.ACTIVE)
                for i in range(n_accounts)]  # fmt: skip
    db.add_all(accounts)
    await db.flush()
    for d in range(days):
        day = (NOW - timedelta(days=40 - d)).date()
        for i, a in enumerate(accounts):
            premium = i % 2
            label = bool(premium) and (d + i) % 3 != 0  # premium accounts: blocked two days of three
            db.add(AccountHealthDay(account_id=a.id, day=day, features={"premium": premium, "days_in_service": 30},
                                    risk=0.05, rating=95, model_version="expert-1", label=label))  # fmt: skip
    await db.commit()
    return user, accounts


async def test_a_learned_model_replaces_the_expert_one_only_when_better(db) -> None:
    from app.services.health import training

    assert await training.train(db, NOW) is None  # nothing labelled yet: nothing to learn
    _, accounts = await labelled_world(db)
    first = await training.train(db, NOW)
    await db.commit()
    assert first is not None and first.active and first.compared_version == "expert-1"
    assert first.auc > first.compared_auc and first.weights["premium"] > 0  # it learned what really happens
    model = await training.active_model(db)
    assert model.learned and model.version == first.version
    second = await training.train(db, NOW)  # the same data again: not better than itself
    await db.commit()
    assert second is not None and not second.active and (await training.active_model(db)).version == first.version
    await snapshots.take_snapshots(db, NOW)
    await db.commit()
    rows = list(await db.scalars(select(AccountHealthDay).where(AccountHealthDay.day == NOW.date())))
    assert rows and {r.model_version for r in rows} == {first.version}  # the ratings come from the learned model


async def test_an_accounts_own_history_moves_its_rating(db) -> None:
    _, accounts = await labelled_world(db, n_accounts=2, days=30)
    await snapshots.take_snapshots(db, NOW, model=EXPERT)
    weak, tough = accounts[1], accounts[0]  # the Premium one was blocked often, the other never
    assert weak.health_rating < tough.health_rating
    assert any(r["factor"] == "own_history" and r["points"] < 0 for r in weak.health_reasons)


async def test_the_owner_sees_the_model_and_can_train_it(db, api) -> None:
    from app.models.enums import UserRole

    owner = User(email="owner@x.io", role=UserRole.OWNER)
    admin = User(email="admin@x.io", role=UserRole.ADMIN)
    db.add_all([owner, admin])
    await db.commit()
    await labelled_world(db)
    r = await api.get("/api/v1/admin/health", headers=bearer(owner))
    body = r.json()
    assert r.status_code == 200 and body["learned"] is False and body["labelled"] == 600 and body["positives"] > 30
    assert body["factors"][0]["factor"] == "near_blocks"  # the expert weights, biggest first
    assert body["snapshots_total"] == 600 + body["pending"] and body["ready_on"] is None  # 200 already reached
    assert datetime.fromisoformat(body["next_training_at"]).weekday() == 0
    assert body["per_day"] == (body["snapshots_today"] if body["pending"] else 0)
    trained = (await api.post("/api/v1/admin/health/train", headers=bearer(owner))).json()
    assert trained["learned"] is True and trained["versions"][0]["active"] is True
    assert (await api.get("/api/v1/admin/health", headers=bearer(admin))).status_code == 403


def test_the_admin_page_says_when_the_outcomes_come() -> None:
    from app.services.health.training import next_training

    nov21, nov26 = date(2026, 11, 21), date(2026, 11, 26)
    pending = [(nov21 + timedelta(days=i), 6) for i in range(6)]  # 21-26 Nov, 6 accounts, nothing labelled yet
    first, ready = snapshots.labelling_dates(0, pending, 200, nov26)
    assert first == date(2026, 11, 29)  # the 21st's week is over on the 28th
    assert ready == date(2027, 1, 1)  # 36 waiting, 164 more at 6 a day = 28 days (27 Nov - 24 Dec), + 8
    assert snapshots.labelling_dates(200, pending, 200, nov26)[1] is None
    assert snapshots.labelling_dates(0, [], 200, nov26) == (None, None)
    assert next_training(datetime(2026, 11, 26, 12, tzinfo=UTC)) == datetime(2026, 11, 30, 4, 10, tzinfo=UTC)
    assert next_training(datetime(2026, 11, 30, 5, tzinfo=UTC)) == datetime(2026, 12, 7, 4, 10, tzinfo=UTC)


# ---- stage 3: safe pace and advice ----


def test_safe_pace_is_the_calmer_of_own_habit_and_the_services_ceiling() -> None:
    from app.services.analytics.limits import Incident, Timeline
    from app.services.health import pace

    calm = Timeline()
    for back in range(1, 11):  # ten calm days of 20 posts and 2 joins
        day = NOW - timedelta(days=back)
        for k in range(20):
            calm.add("message", day.replace(hour=8) + timedelta(minutes=k))
        calm.add("join", day.replace(hour=9))
        calm.add("join", day.replace(hour=10))
    hot_day = NOW - timedelta(days=12)  # 80 posts, then a PeerFlood: not a calm day
    for k in range(80):
        calm.add("message", hot_day.replace(hour=6) + timedelta(minutes=k))
    calm.sort()
    incidents = [Incident(hot_day.replace(hour=20), "peer_flood")]
    own = pace.own_calm_levels(calm, incidents, NOW)
    assert own["message"] == 20 and own["join"] == 2 and own["direct"] is None  # no private messages: no number

    others = {}
    for i in range(6):  # six accounts blocked after 30-60 posts in a day
        line = Timeline()
        for k in range(30 + 6 * i):
            line.add("message", NOW - timedelta(hours=3, minutes=k))
        line.sort()
        others[100 + i] = line
    ceiling = pace.service_ceilings(others, {a: [Incident(NOW, "spam_limited")] for a in others})
    assert 30 <= ceiling["message"] <= 45 and ceiling["join"] is None
    assert pace.safe_pace(own, ceiling, risk=0.1) == {"message": 18, "comment": None, "direct": None, "join": 1}


def test_advice_says_rest_after_an_incident_and_warn_about_joins() -> None:
    from app.services.health.pace import advice

    codes = [a["code"] for a in advice({"days_since_incident": 0, "joins_1d": 5}, 55, {"join": 3, "message": 10})]
    assert codes[0] == "rest" and "no_more_joins" in codes
    assert [a["code"] for a in advice({"days_in_service": 2}, 80, {})] == ["warm_up"]
    assert [a["code"] for a in advice({"days_in_service": 90, "sends_1d": 3}, 92, {"message": 20})] == ["ok"]
    over = advice({"days_in_service": 90, "sends_1d": 40}, 70, {"message": 20, "comment": 5})
    assert over == [{"code": "over_pace", "done": 40, "safe": 25}]


async def test_the_card_gets_the_pace_and_the_advice(db, api) -> None:
    user, busy, calm, _ = await world(db)
    await snapshots.take_snapshots(db, NOW)  # the world's day: at the real date its sends and PeerFlood grow old
    await db.commit()
    who = type("U", (), {"id": user.id, "role": user.role})
    body = (await api.get(f"/api/v1/accounts/{busy.id}/health", headers=bearer(who))).json()
    assert set(body["pace"]) == {"message", "comment", "direct", "join"} and body["advice"]
    assert body["advice"][0]["code"] in ("rest", "slow_down", "warm_up", "over_pace")  # a young account just hit


async def test_the_card_says_what_was_done_today_next_to_the_safe_amount(db, api) -> None:
    user, busy, _, _ = await world(db)  # 40 posts in the last ~7 hours
    await snapshots.take_snapshots(db, datetime.now(UTC))
    await db.commit()
    who = type("U", (), {"id": user.id, "role": user.role})
    body = (await api.get(f"/api/v1/accounts/{busy.id}/health", headers=bearer(who))).json()
    assert set(body["today"]) == {"message", "comment", "direct", "join"}
    assert body["today"]["comment"] == 0 and body["today"]["join"] == 0


# ---- the safe amount is learned per account, day by day (owner, 2026-11-21) ----


def test_the_safe_amount_moves_with_what_each_day_shows() -> None:
    from app.services.health.pace import DayFacts, adjust

    def day(used=0, serious=False, flood=False):
        return DayFacts({"message": used, "comment": 0, "direct": 0, "join": 0}, serious, flood)

    value, code = adjust(None, 20, 0, day(), 80, cap=100)
    assert (value, code) == (20.0, "start")  # from what is known: own level / ceiling / the daily limit
    value, code = adjust(value, 20, 18, day(18), 85, cap=100)
    assert (value, code) == (22.0, "up")  # a calm, healthy day near the amount: a careful step up (+10 %)
    assert adjust(value, 20, 5, day(5), 85, cap=100)[1] == "not_tested"  # far below it: nothing learned
    assert adjust(value, 20, 21, day(21), 55, cap=100) == (22.0, "held_risk")  # near it, but in the risk zone: hold
    assert adjust(value, 20, 21, day(21, flood=True), 80, cap=100)[0] == pytest.approx(17.6)  # a FloodWait: x0.8
    assert adjust(value, 20, 21, day(21, serious=True), 80, cap=100) == (11.0, "incident")  # a block: x0.5
    assert adjust(value, 20, 3, day(3), 30, cap=100)[1] == "critical"  # the critical zone pulls it down daily
    assert adjust(99.0, 20, 99, day(99), 90, cap=100) == (100.0, "up")  # never above the account's own limit
    assert adjust(1.0, 20, 0, day(serious=True), 10, cap=100)[0] == 1.0  # never below one


async def test_the_learned_amount_is_kept_for_the_day_and_moves_the_next(db) -> None:
    from app.services.health.pace import DayFacts

    _, busy, calm, _ = await world(db)
    await snapshots.take_snapshots(db, NOW)
    first = dict(calm.health_pace)
    assert first["message"] and calm.health_pace_state["moves"]["message"]["code"] == "start"
    await snapshots.take_snapshots(db, NOW + timedelta(hours=3))
    assert calm.health_pace == first  # one step a day
    tested = DayFacts({"message": first["message"], "comment": 0, "direct": 0, "join": 0}, False, False)
    snapshots.learn_pace(calm, {}, {}, tested, 0.05, 90, {}, (NOW + timedelta(days=1)).date())
    assert calm.health_pace["message"] > first["message"]  # it used the amount yesterday without trouble
    assert calm.health_pace_state["moves"]["message"]["code"] == "up"


# ---- the state right now outweighs the history (owner, 2026-11-22: "a blocked account showed green") ----


async def test_a_blocked_account_is_not_green_even_before_the_next_snapshot(db, api) -> None:
    from app.models.enums import SpamStatus

    user, busy, calm, _ = await world(db)
    await snapshots.take_snapshots(db, datetime.now(UTC))
    await db.commit()
    assert calm.health_rating >= 70  # green
    calm.spam_status = SpamStatus.BLOCKED  # @SpamBot said "blocked" after the snapshot
    busy.spam_status, busy.spam_until = SpamStatus.LIMITED, datetime.now(UTC) + timedelta(days=2)
    await db.commit()
    who = type("U", (), {"id": user.id, "role": user.role})
    body = (await api.get(f"/api/v1/accounts/{calm.id}/health", headers=bearer(who))).json()
    assert body["rating"] <= 5 and body["zone"] == "critical" and body["reasons"][0]["factor"] == "blocked_now"
    assert body["advice"][0]["code"] == "blocked"
    limited = (await api.get(f"/api/v1/accounts/{busy.id}/health", headers=bearer(who))).json()
    assert limited["rating"] <= 25 and limited["advice"][0]["code"] == "limited_until"
    listed = {
        a["id"]: a["health_rating"] for a in (await api.get("/api/v1/accounts", headers=bearer(who))).json()["items"]
    }
    assert listed[calm.id] <= 5  # the list says so at once too
    await snapshots.take_snapshots(db, datetime.now(UTC))
    assert calm.health_rating <= 5  # and the next snapshot keeps it


async def test_a_switched_off_account_shows_no_old_rating(db) -> None:
    _, busy, calm, _ = await world(db)
    await snapshots.take_snapshots(db, NOW)
    calm.status = AccountStatus.DISCONNECTED
    assert snapshots.effective(calm, NOW)[0] is None


def test_working_as_hard_as_blocked_accounts_did_is_not_green() -> None:
    """Owner, 2026-11-22: accounts were green, then got blocked. The load is now compared with what blocked accounts
    did the day before and with the account's own safe amount."""
    ratios = snapshots.load_ratios(
        {"messages_1d": 30, "joins_1d": 12}, {"message": 20, "join": 30}, {"message": 40.0, "join": 10.0}
    )
    assert ratios == {"load_vs_safe": 1.5, "load_vs_blocks": 1.2}  # the worst action counts
    base = {"days_in_service": 60, "dialogs_7d": 10, "sends_1d": 30, "sends_7d": 120}
    assert rate(**base) >= 85
    assert rate(**base, load_vs_blocks=1.0) < 70  # as much as blocked accounts did: out of the green
    assert rate(**base, load_vs_blocks=1.5) < 40  # half again as much: critical
    assert rate(**base, load_vs_safe=2.0) < 60  # twice its own safe amount
