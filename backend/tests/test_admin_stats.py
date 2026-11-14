"""Global admin statistics (7.6): counted from the tables, admin and owner only."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models import AiUsage, Payment, Plan, Problem, Publication, TgAccount
from app.models.enums import (
    PaymentStatus,
    ProblemSeverity,
    ProblemType,
    PublicationStatus,
)

from tests.test_admin_users import NOW, get, world  # isort: skip  # noqa: F401

# ruff: noqa: F811


class FakeRedis:
    def __init__(self, alive=True, queue=3, owners=2, broken=False):
        self.alive, self.queue, self.owners, self.broken = alive, queue, owners, broken

    async def exists(self, key):
        if self.broken:
            raise ConnectionError("down")
        assert key == "arq:queue:health-check"
        return 1 if self.alive else 0

    async def zcard(self, key):
        assert key == "arq:queue"
        return self.queue

    async def zrange(self, *args, **kwargs):
        raise ConnectionError("down")

    async def scan_iter(self, match=None):
        assert match == "tg:account_owner:*"
        if self.broken:
            raise ConnectionError("down")
        for i in range(self.owners):
            yield f"tg:account_owner:{i}"


async def plan(w, code):
    return await w.db.scalar(select(Plan).where(Plan.code == code))


async def pay(w, user, code, days_ago, status=PaymentStatus.PAID, amount=None):
    p = await plan(w, code)
    when = NOW - timedelta(days=days_ago)
    row = Payment(user_id=user.id, plan_id=p.id, amount=Decimal(str(amount if amount is not None else p.price_usdt)),
                  status=status, paid_at=when if status == PaymentStatus.PAID else None)  # fmt: skip
    w.db.add(row)
    await w.db.commit()
    return row


async def test_stats_need_a_role(world):
    w = world
    for part in ("users", "finance", "telegram", "errors", "ai", "system"):
        assert (await get(w, f"/stats/{part}", who=w.anna)).status_code == 403, part
        assert (await w.c.get(f"/api/v1/admin/stats/{part}")).status_code == 401, part
    assert (await get(w, "/stats/users", days=0)).status_code == 422
    assert (await get(w, "/stats/users", days=400)).status_code == 422


async def test_users_block(world):
    w = world
    recent = await w.db.scalar(select(Publication).where(Publication.status == PublicationStatus.SENT))
    recent.scheduled_at = NOW - timedelta(hours=2)  # one send inside the last 24 hours
    await w.db.commit()
    body = (await get(w, "/stats/users", days=30)).json()
    assert body["total"] == 5 and body["blocked"] == 1
    assert body["new"] == 4  # bob was registered 40 days ago
    assert body["active_24h"] == 1 and body["active_7d"] == 1  # only anna has sends
    states = {s["state"]: s["users"] for s in body["subscriptions"]}
    assert states["trial"] == 1 and states["active"] == 1 and states["expired"] == 3  # owner and admin have none
    assert len(body["registrations"]) >= 30 and sum(d["count"] for d in body["registrations"]) == 4
    assert (await get(w, "/stats/users", who=w.owner)).status_code == 200


async def test_finance_block(world):
    w = world
    await pay(w, w.bob, "pro", 40)  # bob's first payment is before the period
    await pay(w, w.bob, "pro", 3)  # ... so this one is a renewal
    await pay(w, w.anna, "start", 2)  # anna pays for the first time
    await pay(w, w.carl, "start", 1, status=PaymentStatus.PENDING)  # not paid: not counted
    pro, start = await plan(w, "pro"), await plan(w, "start")

    body = (await get(w, "/stats/finance", days=30)).json()
    assert body["paid_count"] == 2
    assert body["paid_total"] == float(pro.price_usdt + start.price_usdt)
    assert body["new_payers"] == 1 and body["renewals"] == 1
    assert body["mrr"] > 0  # bob's running pro subscription
    assert round(body["mrr"], 2) == round(float(pro.price_usdt) * 30 / pro.period_days, 2)
    by_plan = {p["code"]: p for p in body["by_plan"]}
    assert by_plan["pro"]["subscribers"] == 1 and by_plan["pro"]["revenue"] == float(pro.price_usdt)
    assert by_plan["start"]["revenue"] == float(start.price_usdt) and by_plan["start"]["subscribers"] == 0
    assert body["churned"] == 1  # carl: ended 9 days ago, the grace period is over
    assert sum(d["amount"] for d in body["revenue"]) == body["paid_total"]
    assert [r["status"] for r in body["recent"]][0] == "pending" and len(body["recent"]) == 4
    assert body["recent"][0]["user_email"] == "carl@x.io"


async def test_churn_counts_subscriptions_that_ended_in_the_period(world):
    w = world
    # carl's start plan ended 9 days ago, the grace period is 3 days: it expired 6 days ago, inside 30 days ...
    assert (await get(w, "/stats/finance", days=30)).json()["churned"] == 1
    # ... and not inside 3 days
    assert (await get(w, "/stats/finance", days=3)).json()["churned"] == 0


async def test_telegram_block(world):
    w = world
    accounts = list(await w.db.scalars(select(TgAccount)))
    accounts[0].is_premium = True
    accounts[1].status = "paused"
    await w.db.commit()
    body = (await get(w, "/stats/telegram", days=7)).json()
    assert body["accounts"] == 3 and body["premium"] == 1 and body["active_campaigns"] == 1
    by_status = {s["status"]: s["count"] for s in body["by_status"]}
    assert by_status == {"active": 2, "paused": 1}
    sends = {s["status"]: s["count"] for s in body["sends"]}
    assert sends["sent"] == 3 and sends["failed"] == 1 and sends["pending"] == 1
    assert body["success_rate"] == 75.0 and body["per_day"] == round(3 / 7, 1)
    assert sum(d["sent"] for d in body["series"]) == 3 and sum(d["failed"] for d in body["series"]) == 1
    assert len(body["series"]) >= 7


async def test_telegram_success_rate_is_null_without_finished_sends(world):
    w = world
    for pub in await w.db.scalars(select(Publication)):
        pub.status = PublicationStatus.PENDING
    await w.db.commit()
    assert (await get(w, "/stats/telegram")).json()["success_rate"] is None


async def test_errors_block(world):
    w = world
    for pub in await w.db.scalars(select(Publication).where(Publication.status == PublicationStatus.FAILED)):
        pub.error_code = "PEER_FLOOD"
    await w.db.commit()
    body = (await get(w, "/stats/errors")).json()
    assert body["failed"] == 1
    assert body["top_codes"] == [{"code": "PEER_FLOOD", "count": 1}]
    assert body["top_users"] == [{"user_id": w.anna.id, "email": "anna@x.io", "failed": 1, "sent": 3}]
    account = body["top_accounts"][0]
    assert account["failed"] == 1 and account["owner_email"] == "anna@x.io"


async def test_ai_block_estimates_the_cost_from_the_prices(world, monkeypatch):
    w = world
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "ai_price_input_per_mtok", 1.0)
    monkeypatch.setattr(settings, "ai_price_output_per_mtok", 5.0)
    monkeypatch.setattr(settings, "ai_price_cache_read_per_mtok", 0.1)
    monkeypatch.setattr(settings, "ai_price_cache_write_per_mtok", 1.25)
    w.db.add_all([
        AiUsage(user_id=w.anna.id, kind="generate", model="m", input_tokens=1_000_000, output_tokens=200_000,
                cache_read_tokens=500_000, cache_write_tokens=100_000),
        AiUsage(user_id=w.bob.id, kind="edit", model="m", input_tokens=100_000, output_tokens=10_000),
    ])  # fmt: skip
    await w.db.commit()
    body = (await get(w, "/stats/ai")).json()
    assert body["requests"] == 2 and body["input_tokens"] == 1_100_000 and body["output_tokens"] == 210_000
    # anna: 1 + 1 + 0.05 + 0.125 = 2.175; bob: 0.1 + 0.05 = 0.15
    assert body["cost"] == 2.325
    assert [u["email"] for u in body["top_users"]] == ["anna@x.io", "bob@x.io"]
    assert body["top_users"][0]["cost"] == 2.175 and body["top_users"][0]["requests"] == 1
    assert {k["kind"]: k["requests"] for k in body["by_kind"]} == {"generate": 1, "edit": 1}
    assert round(sum(d["cost"] for d in body["series"]), 3) == 2.325


async def test_system_block(world, monkeypatch):
    w = world
    import app.api.deps as deps

    monkeypatch.setattr(deps, "_redis", lambda: FakeRedis(alive=True, queue=3, owners=2))
    w.db.add(Problem(user_id=w.anna.id, key="k1", type=ProblemType.ACCOUNT_DEAD, severity=ProblemSeverity.CRITICAL))
    pending = w.queued
    pending.scheduled_at = NOW - timedelta(minutes=20)  # planned long ago and still waiting
    failed = await w.db.scalar(select(Publication).where(Publication.status == PublicationStatus.FAILED))
    failed.error_code, failed.scheduled_at = "TG_WEIRD", NOW - timedelta(hours=1)
    await w.db.commit()

    body = (await get(w, "/stats/system")).json()
    assert body["worker_alive"] is True and body["queue_length"] == 3 and body["connected_clients"] == 2
    assert body["overdue_sends"] == 1 and body["service_errors_24h"] == 1 and body["maintenance"] is False
    assert body["open_problems"] == [{"type": "account_dead", "count": 1}]

    monkeypatch.setattr(deps, "_redis", lambda: FakeRedis(alive=False))
    assert (await get(w, "/stats/system")).json()["worker_alive"] is False


async def test_system_block_survives_a_dead_redis(world, monkeypatch):
    import app.api.deps as deps

    monkeypatch.setattr(deps, "_redis", lambda: FakeRedis(broken=True))
    r = await get(world, "/stats/system")
    assert r.status_code == 200
    body = r.json()
    assert body["worker_alive"] is None and body["queue_length"] is None and body["connected_clients"] is None


async def test_finance_ignores_admins_and_the_owner(world):
    w = world
    await pay(w, w.bob, "pro", 3)
    before = (await get(w, "/stats/finance", days=30)).json()

    # the owner and the admin hold paid plans and have paid invoices (granted by hand / tests): not business
    from app.services.billing.subscription import grant_plan

    for staff in (w.owner, w.admin):
        await grant_plan(w.db, staff.id, "business", 30)
        await pay(w, staff, "business", 1)
    await w.db.commit()

    after = (await get(w, "/stats/finance", days=30)).json()
    for key in ("paid_count", "paid_total", "mrr", "new_payers", "renewals", "churned"):
        assert after[key] == before[key], key
    assert after["by_plan"] == before["by_plan"]
    assert after["revenue"] == before["revenue"]
    assert [p["user_email"] for p in after["recent"]] == [p["user_email"] for p in before["recent"]]
    assert "owner@x.io" not in str(after) and "admin@x.io" not in str(after)


@pytest.fixture
async def arq_redis():
    from arq.connections import ArqRedis

    client = ArqRedis.from_url("redis://localhost:6379/14")
    try:
        await client.ping()
    except Exception:
        pytest.skip("Redis is not running")
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


async def test_system_queue_and_connected_accounts(world, arq_redis, monkeypatch):
    """The two tiles open lists: each queued job with its account and owner, each connected account with its jobs."""
    import app.api.deps as deps

    w = world
    monkeypatch.setattr(deps, "_redis", lambda: arq_redis)
    anna_acc = await w.db.scalar(select(TgAccount).where(TgAccount.user_id == w.anna.id).order_by(TgAccount.id))
    bob_acc = await w.db.scalar(select(TgAccount).where(TgAccount.user_id == w.bob.id))
    await arq_redis.enqueue_job("publish", w.queued.id, _job_id="publish:1")
    await arq_redis.enqueue_job("sync_chats", bob_acc.id, _job_id="sync:1", _defer_by=timedelta(hours=1))
    await arq_redis.enqueue_job("tick", _job_id="cron:tick:1")
    await arq_redis.set("arq:in-progress:cron:tick:1", b"1")
    await arq_redis.set(f"tg:account_owner:{anna_acc.id}", b"worker-1", px=60_000)
    await arq_redis.set("tg:account_owner:999999", b"worker-2", px=60_000)  # an account deleted meanwhile

    body = (await get(w, "/stats/system/queue")).json()
    assert body["total"] == 3
    jobs = body["jobs"]
    states = [(j["function"], j["state"]) for j in jobs]
    assert states == [("tick", "running"), ("publish", "waiting"), ("sync_chats", "scheduled")]
    publish = jobs[1]
    assert publish["account_id"] == anna_acc.id and publish["owner"] == "anna@x.io"
    assert publish["args"] == [str(w.queued.id)]
    assert jobs[2]["account_id"] == bob_acc.id and jobs[2]["user_id"] == w.bob.id
    assert jobs[0]["account_id"] is None

    body = (await get(w, "/stats/system/clients")).json()
    assert body["total"] == 2
    by_id = {a["account_id"]: a for a in body["accounts"]}
    assert by_id[anna_acc.id]["owner"] == "anna@x.io" and by_id[anna_acc.id]["worker"] == "worker-1"
    assert by_id[anna_acc.id]["jobs"] == ["publish"] and 0 < by_id[anna_acc.id]["lock_expires_in"] <= 60
    assert by_id[999999]["name"] is None and by_id[999999]["owner"] is None

    for path in ("/stats/system/queue", "/stats/system/clients"):
        assert (await get(w, path, who=w.anna)).status_code == 403


async def test_system_lists_survive_a_dead_redis(world, monkeypatch):
    import app.api.deps as deps

    monkeypatch.setattr(deps, "_redis", lambda: FakeRedis(broken=True))
    assert (await get(world, "/stats/system/queue")).json() == {"total": None, "jobs": []}
    assert (await get(world, "/stats/system/clients")).json() == {"total": None, "accounts": []}


async def test_group_search_and_folder_jobs_show_their_account_and_owner(world, arq_redis, monkeypatch):
    """The jobs of the topic search, of building folders and of backup sessions are listed with whose they are."""
    import app.api.deps as deps
    from app.models import DiscoverySearch, GroupCollection

    w = world
    monkeypatch.setattr(deps, "_redis", lambda: arq_redis)
    acc = await w.db.scalar(select(TgAccount).where(TgAccount.user_id == w.anna.id).order_by(TgAccount.id))
    search = DiscoverySearch(user_id=w.anna.id, account_id=acc.id, topic="crypto")
    collection = GroupCollection(
        user_id=w.anna.id, topic="crypto", lead_account_id=acc.id, account_ids=[acc.id], chats=[]
    )
    w.db.add_all([search, collection])
    await w.db.commit()
    await arq_redis.enqueue_job("discovery_search", search.id, _job_id="discovery:1")
    await arq_redis.enqueue_job("collection_step", collection.id, _job_id="collection:1")
    await arq_redis.enqueue_job("leave_folder", acc.id, 5, True, _job_id="leave_folder:1")
    await arq_redis.enqueue_job("backup_session_create", acc.id, False, _job_id="backup_create:1")
    await arq_redis.enqueue_job("session_failover", acc.id, _job_id="failover:1")

    jobs = (await get(w, "/stats/system/queue")).json()["jobs"]
    by_function = {j["function"]: j for j in jobs}
    assert set(by_function) == {
        "discovery_search",
        "collection_step",
        "leave_folder",
        "backup_session_create",
        "session_failover",
    }
    for job in jobs:
        assert job["account_id"] == acc.id and job["owner"] == "anna@x.io", job["function"]
