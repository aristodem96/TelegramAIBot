"""Analytics levels of the plan and the CSV export (ADR-028)."""

import csv
import io
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models import AuditLog, Chat
from app.models.enums import PublicationStatus
from app.services.analytics.export import cell, to_csv
from app.services.billing.plans import ensure_default_plans, list_plans
from app.services.billing.subscription import grant_plan

from tests.test_analytics import FROM, TO, auth, get, world  # isort: skip  # noqa: F401

# ruff: noqa: F811


@pytest.fixture(autouse=True)
def enforce(monkeypatch):
    monkeypatch.setattr(get_settings(), "billing_enforce", True)


LEVELS = {"start": "basic", "pro": "full", "business": "full_export"}


async def plan(w, code, user=None):
    """Every plan has all features by default (ADR-058); the owner can still limit them, which is what is checked."""
    await ensure_default_plans(w.db)  # tests create tables without the migration's seed
    for p in await list_plans(w.db, only_active=False):
        p.analytics = LEVELS.get(p.code, p.analytics)
    await grant_plan(w.db, (user or w.a).id, code, 30)
    await w.db.commit()


def rows_of(response) -> list[list[str]]:
    assert response.content.startswith("﻿".encode())  # BOM for Excel
    return list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))


# ---- levels ----


async def test_basic_level_sees_lists_but_not_details(world):
    w = world
    await plan(w, "start")
    for path in ("/overview", "/accounts", "/chats", "/campaigns", "/errors"):
        assert (await get(w, path)).status_code == 200, path
    for path in (f"/accounts/{w.alice.id}", f"/chats/{w.chat.id}", f"/campaigns/{w.camp.id}"):
        r = await get(w, path)
        assert r.status_code == 402, path
        assert r.json()["code"] == "ANALYTICS_LEVEL"
        assert r.json()["params"]["feature"] == "details" and r.json()["params"]["plan"] == "pro"


async def test_basic_level_is_limited_to_thirty_days(world):
    w = world
    await plan(w, "start")
    ok = await get(w, "/overview", date_from="2026-02-10T00:00:00+02:00", date_to="2026-03-12T00:00:00+02:00")
    assert ok.status_code == 200  # exactly 30 days
    r = await get(w, "/overview", date_from="2026-02-09T00:00:00+02:00", date_to="2026-03-12T00:00:00+02:00")
    assert r.status_code == 402 and r.json()["code"] == "ANALYTICS_LEVEL"
    assert r.json()["params"] == {
        "feature": "period",
        "needed": "full",
        "plan": "pro",
        "level": "basic",
        "max_days": 30,
    }
    r = await get(w, "/errors", date_from="2026-01-01T00:00:00+02:00")
    assert r.status_code == 402


async def test_full_level_has_details_and_long_periods_but_no_export(world):
    w = world
    await plan(w, "pro")
    assert (await get(w, f"/accounts/{w.alice.id}")).status_code == 200
    assert (await get(w, f"/campaigns/{w.camp.id}")).status_code == 200
    assert (await get(w, "/overview", date_from="2026-01-01T00:00:00+02:00")).status_code == 200
    r = await get(w, "/export/publications")
    assert r.status_code == 402
    assert r.json()["params"]["feature"] == "export" and r.json()["params"]["plan"] == "business"


async def test_nothing_is_limited_when_billing_is_not_enforced(world, monkeypatch):
    w = world
    await plan(w, "start")
    monkeypatch.setattr(get_settings(), "billing_enforce", False)
    assert (await get(w, f"/accounts/{w.alice.id}")).status_code == 200
    assert (await get(w, "/export/accounts")).status_code == 200


async def test_an_ended_subscription_keeps_its_analytics_level(world):
    w = world
    await plan(w, "business")
    from app.models import Subscription

    sub = await w.db.scalar(select(Subscription).where(Subscription.user_id == w.a.id))
    sub.active_until = datetime.now(UTC) - timedelta(days=30)  # past the grace period too
    await w.db.commit()
    assert (await get(w, f"/accounts/{w.alice.id}")).status_code == 200  # the history stays readable
    assert (await get(w, "/export/accounts")).status_code == 200


# ---- export ----


async def test_export_publications(world):
    w = world
    await plan(w, "business")
    r = await get(w, "/export/publications")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv") and r.headers["x-export-truncated"] == "false"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["content-disposition"] == 'attachment; filename="publications_2026-03-10_2026-03-12.csv"'
    table = rows_of(r)
    header, body = table[0], table[1:]
    assert header[:4] == ["id", "planned_at", "sent_at", "status"]
    assert len(body) == 9  # the user's sends of the three days; not the old one, not the other user's
    status = header.index("status")
    assert sorted({row[status] for row in body}) == ["failed", "pending", "retry", "sent", "skipped"]
    assert {row[header.index("chat")] for row in body} == {"Crypto Chat", "Quiet", "News"}
    assert "Secret" not in r.text and "Foreign" not in r.text and "Mallory" not in r.text

    failed = await get(w, "/export/publications", status="failed")
    assert {row[status] for row in rows_of(failed)[1:]} == {"failed"} and len(rows_of(failed)) == 4  # header + 3


async def test_export_summaries(world):
    w = world
    await plan(w, "business")
    errors = rows_of(await get(w, "/export/errors"))
    assert errors[0] == ["code", "category", "count", "accounts", "chats", "last_at"]
    assert errors[1][:3] == ["CHAT_WRITE_FORBIDDEN", "chat_forbidden", "2"]  # the most frequent first

    accounts = rows_of(await get(w, "/export/accounts"))
    by_name = {row[1]: row for row in accounts[1:]}
    assert set(by_name) == {"Alice", "'@bobby", "Dead"}  # a leading @ is guarded like = + -
    assert by_name["Alice"][accounts[0].index("sent")] == "3"

    chats = rows_of(await get(w, "/export/chats"))
    assert {row[1] for row in chats[1:]} >= {"Crypto Chat", "Quiet"}

    campaigns = rows_of(await get(w, "/export/campaigns"))
    assert {row[1] for row in campaigns[1:]} == {"Spring", "Draft"}

    only = rows_of(await get(w, "/export/accounts", account_id=w.alice.id))
    assert [row[1] for row in only[1:]] == ["Alice"]
    assert (await get(w, "/export/nothing")).status_code == 422


async def test_export_is_audited_and_cannot_reach_other_users(world):
    w = world
    await plan(w, "business")
    await get(w, "/export/accounts")
    entry = await w.db.scalar(select(AuditLog).where(AuditLog.action == "analytics.export"))
    assert entry.actor_user_id == w.a.id and entry.data == {"kind": "accounts", "rows": 3, "truncated": False}
    # the other user has no plan: no export; and a request with the other's account id returns nothing of theirs
    assert (await get(w, "/export/accounts", user=w.b)).status_code == 402
    await plan(w, "business", w.b)
    theirs = rows_of(await get(w, "/export/accounts", user=w.b, account_id=w.alice.id))
    assert theirs[1:] == []


async def test_export_cuts_at_the_row_limit(world, monkeypatch):
    w = world
    await plan(w, "business")
    monkeypatch.setattr("app.services.analytics.export.ROWS_LIMIT", 4)
    r = await get(w, "/export/publications")
    assert r.headers["x-export-truncated"] == "true" and len(rows_of(r)) == 1 + 4


async def test_export_is_safe_for_spreadsheets(world):
    w = world
    await plan(w, "business")
    chat = await w.db.get(Chat, w.chat.id)
    chat.title = '=HYPERLINK("http://evil","click")'
    await w.db.commit()
    table = rows_of(await get(w, "/export/publications"))
    titles = {row[table[0].index("chat")] for row in table[1:]}
    assert '\'=HYPERLINK("http://evil","click")' in titles
    assert not any(t.startswith("=") for t in titles)


def test_cells():
    assert cell(None) == "" and cell(True) == "yes" and cell(0) == "0" and cell(1.5) == "1.5"
    assert cell("=1+1") == "'=1+1" and cell("-5 chats") == "'-5 chats" and cell("@name") == "'@name"
    assert cell(PublicationStatus.SENT) == "sent"
    assert cell(datetime(2026, 3, 10, tzinfo=UTC)).startswith("2026-03-10T00:00:00")
    assert to_csv(["a", "b"], [["x,y", 'say "hi"']]).decode("utf-8-sig") == 'a,b\r\n"x,y","say ""hi"""\r\n'
