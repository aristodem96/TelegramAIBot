"""Tracked links of the owner's advertising: the public redirect, what is recorded, signups and the admin numbers."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from app.api.deps import get_throttle
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import LinkVisit, Payment, TrackedLink, User
from app.models.enums import PaymentStatus, UserRole
from app.services import links as service
from app.services.auth import Throttle
from app.services.billing.plans import ensure_default_plans, get_plan

from tests.test_auth import FakeCounter  # isort: skip

IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/17.0 Mobile/15E148 Safari/604.1"
)
CHROME = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
ANDROID = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Mobile Safari/537.36"
)
PREVIEW = "TelegramBot (like TwitterBot)"


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


def test_the_browser_string_gives_device_browser_system_and_tells_previews_from_people() -> None:
    assert service.parse_agent(IPHONE) == ("mobile", "Safari", "iOS", False)
    assert service.parse_agent(CHROME) == ("desktop", "Chrome", "Windows", False)
    assert service.parse_agent(ANDROID) == ("mobile", "Chrome", "Android", False)
    for bot in (PREVIEW, "python-requests/2.31", "Googlebot/2.1", "facebookexternalhit/1.1", "curl/8.0", "", None):
        assert service.parse_agent(bot)[3] is True, bot  # not a click


def test_a_target_is_a_path_of_this_site_only() -> None:
    for good in ("/", "/register", "/#pricing", "/login?x=1&y=2"):
        assert service.check_target(good) == good
    assert service.check_target("  ") == "/"
    for bad in ("//evil.example", "https://evil.example", "javascript:alert(1)", "/a b", "register", "/" + "a" * 250):
        with pytest.raises(service.LinkError) as error:
            service.check_target(bad)
        assert error.value.code == "LINK_TARGET_INVALID", bad


def test_the_referrer_is_a_host_and_the_site_itself_is_none() -> None:
    assert service.referrer_host("https://t.me/somechannel/12", "telegram-ai-bot.my") == "t.me"
    assert service.referrer_host("https://telegram-ai-bot.my/faq", "telegram-ai-bot.my") is None
    assert service.referrer_host(None, "x") is None
    assert service.language_of("uk-UA,uk;q=0.9,en;q=0.8") == "uk-ua"


@pytest.fixture
async def world(db):
    owner = User(email="o@x.io", role=UserRole.OWNER)
    user = User(email="u@x.io")
    db.add_all([owner, user])
    await db.flush()
    link = await service.create_link(db, owner.id, "Channel X, post 12 Nov", "/register")
    await db.commit()
    app = create_app()
    counter = FakeCounter()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_throttle] = lambda: Throttle(counter)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="https://t") as client:
        yield type("W", (), dict(c=client, owner=owner, user=user, link=link, db=db))


async def hit(w, agent=CHROME, code=None, **headers):
    return await w.c.get(
        f"/api/v1/r/{code or w.link.code}", headers={"user-agent": agent, **headers}, follow_redirects=False
    )


async def test_a_visit_redirects_records_what_the_browser_told_and_sets_the_cookie(world):
    w = world
    r = await hit(w, IPHONE, **{"accept-language": "uk-UA,uk;q=0.9", "referer": "https://t.me/somechannel"})
    assert r.status_code == 302 and r.headers["location"] == f"/register?ref={w.link.code}"  # ADR-054
    assert service.COOKIE in r.headers["set-cookie"] and w.link.code in r.headers["set-cookie"]
    visit = await w.db.scalar(select(LinkVisit))
    assert (visit.device, visit.browser, visit.os, visit.is_bot) == ("mobile", "Safari", "iOS", False)
    assert (visit.language, visit.referrer, visit.new_visitor) == ("uk-ua", "t.me", True)
    assert visit.visitor and "127" not in visit.visitor  # a hash, never the address


async def test_a_repeat_within_seconds_is_one_visit_and_a_later_one_is_a_return(world):
    w = world
    await hit(w)
    await hit(w)  # a double click
    assert len(list(await w.db.scalars(select(LinkVisit)))) == 1
    first = await w.db.scalar(select(LinkVisit))
    first.visited_at = datetime.now(UTC) - timedelta(minutes=5)
    await w.db.commit()
    await hit(w)
    rows = list(await w.db.scalars(select(LinkVisit).order_by(LinkVisit.id)))
    assert [v.new_visitor for v in rows] == [True, False]


async def test_a_link_preview_is_counted_apart_and_does_not_set_the_signup_cookie(world):
    w = world
    r = await hit(w, PREVIEW)
    assert r.status_code == 302 and "set-cookie" not in r.headers
    assert (await w.db.scalar(select(LinkVisit))).is_bot is True
    stats = (await service.totals(w.db, [w.link.id]))[w.link.id]
    assert (stats["clicks"], stats["bots"]) == (0, 1)
    head = await w.c.head(f"/api/v1/r/{w.link.code}")
    assert head.status_code == 302
    assert len(list(await w.db.scalars(select(LinkVisit)))) == 1  # a HEAD is a probe, not a visit


async def test_an_unknown_or_switched_off_code_still_lands_on_the_home_page_without_a_trace(world):
    w = world
    r = await hit(w, code="nosuchcd")
    assert r.status_code == 302 and r.headers["location"] == "/" and "set-cookie" not in r.headers
    w.link.is_active = False
    await w.db.commit()
    r = await hit(w)
    assert r.headers["location"] == "/"
    assert list(await w.db.scalars(select(LinkVisit))) == []


async def test_who_registers_after_the_link_is_counted_and_who_pays_too(world):
    w = world
    await hit(w)
    assert w.c.cookies.get(service.COOKIE) == w.link.code  # the browser keeps it and sends it with the sign-up
    r = await w.c.post(
        "/api/v1/auth/register",
        json={"email": "new@x.io", "password": "a-long-password-123", "accept_terms": True},
    )
    assert r.status_code == 201, r.text
    w.c.cookies.clear()  # another visitor, who did not come through the link
    plain = await w.c.post(
        "/api/v1/auth/register", json={"email": "plain@x.io", "password": "a-long-password-123", "accept_terms": True}
    )
    assert plain.status_code == 201  # no cookie: not from the link
    new = await w.db.scalar(select(User).where(User.email == "new@x.io"))
    assert new.signup_link_id == w.link.id
    assert (await w.db.scalar(select(User).where(User.email == "plain@x.io"))).signup_link_id is None
    await ensure_default_plans(w.db)
    plan = await get_plan(w.db, "start")
    w.db.add(Payment(user_id=new.id, plan_id=plan.id, amount=Decimal("15"), status=PaymentStatus.PAID))
    await w.db.commit()
    stats = (await service.totals(w.db, [w.link.id]))[w.link.id]
    assert (stats["clicks"], stats["unique"], stats["registrations"], stats["paid"]) == (1, 1, 1, 1)


async def test_the_admin_makes_reads_edits_and_deletes_links_and_only_staff_may(world):
    w = world
    assert (await w.c.get("/api/v1/admin/links", headers=auth(w.user))).status_code == 403
    assert (await w.c.get("/api/v1/admin/links")).status_code == 401
    made = await w.c.post(
        "/api/v1/admin/links", json={"name": " Ad  in  chat ", "target": "/#pricing"}, headers=auth(w.owner)
    )
    assert made.status_code == 201, made.text
    body = made.json()
    assert (
        body["name"] == "Ad in chat"
        and body["target"] == "/#pricing"
        and len(body["code"]) == 8
        and body["totals"]["clicks"] == 0
    )
    bad = await w.c.post(
        "/api/v1/admin/links", json={"name": "x", "target": "https://evil.example"}, headers=auth(w.owner)
    )
    assert bad.status_code == 422 and bad.json()["code"] == "LINK_TARGET_INVALID"
    listed = (await w.c.get("/api/v1/admin/links", headers=auth(w.owner))).json()
    assert {x["name"] for x in listed} == {"Channel X, post 12 Nov", "Ad in chat"}
    edited = await w.c.patch(
        f"/api/v1/admin/links/{body['id']}",
        json={"name": "Renamed", "is_active": False, "target": "/register"},
        headers=auth(w.owner),
    )
    assert (
        edited.json()["name"] == "Renamed"
        and edited.json()["is_active"] is False
        and edited.json()["target"] == "/register"
    )
    assert (await w.c.delete(f"/api/v1/admin/links/{body['id']}", headers=auth(w.owner))).status_code == 204
    assert (await w.c.get(f"/api/v1/admin/links/{body['id']}", headers=auth(w.owner))).status_code == 404


async def test_the_detail_shows_days_sources_devices_and_the_latest_visits(world):
    w = world
    await hit(w, IPHONE, referer="https://t.me/a", **{"accept-language": "uk"})
    await hit(w, CHROME, referer="https://t.me/b", **{"accept-language": "en-US"})
    await hit(w, PREVIEW)
    d = (await w.c.get(f"/api/v1/admin/links/{w.link.id}", headers=auth(w.owner))).json()
    assert (d["link"]["totals"]["clicks"], d["link"]["totals"]["unique"], d["link"]["totals"]["bots"]) == (2, 2, 1)
    assert len(d["series"]) == 30 and d["series"][-1]["clicks"] == 2 and d["series"][-1]["unique"] == 2
    assert d["referrers"] == [{"value": "t.me", "count": 2}]
    assert {x["value"] for x in d["devices"]} == {"mobile", "desktop"}
    assert {x["value"] for x in d["browsers"]} == {"Safari", "Chrome"}
    assert {x["value"] for x in d["languages"]} == {"uk", "en-us"}
    assert len(d["recent"]) == 3 and d["recent"][0]["is_bot"] is True  # the newest first, previews marked
    gone = await w.c.delete(f"/api/v1/admin/links/{w.link.id}", headers=auth(w.owner))
    assert gone.status_code == 204 and list(await w.db.scalars(select(LinkVisit))) == []  # the visits go with the link
    assert await w.db.scalar(select(TrackedLink).where(TrackedLink.id == w.link.id)) is None


# ---- ADR-054: sources, funnel, cost ----


def test_the_redirect_tells_the_page_which_link_it_was() -> None:
    assert service.with_ref("/", "abc") == "/?ref=abc"
    assert service.with_ref("/#pricing", "abc") == "/?ref=abc#pricing"
    assert service.with_ref("/login?x=1", "abc") == "/login?x=1&ref=abc"


async def register(w, email, source=None, cookies=None):
    body = {"email": email, "password": "strong-pass-123", "accept_terms": True}
    if source is not None:
        body["source"] = source
    return await w.c.post("/api/v1/auth/register", json=body, cookies=cookies or {})


async def test_the_last_touch_gets_the_registration_and_the_first_is_kept(world):
    w = world
    first = {"kind": "link", "ref": w.link.code, "landing": "/register"}
    last = {"kind": "utm", "source": "lolz", "medium": "forum", "campaign": "review", "landing": "/"}
    r = await register(w, "a@example.com", {"first": first, "last": last}, cookies={service.COOKIE: w.link.code})
    assert r.status_code == 201, r.text
    a = await w.db.scalar(select(User).where(User.email == "a@example.com"))
    assert a.signup_link_id is None  # the forum came last: the link gets no credit, even with its cookie
    assert a.signup_source["source"] == "lolz" and a.first_source["ref"] == w.link.code

    await register(w, "b@example.com", {"last": {"kind": "link", "ref": w.link.code.upper()}})
    b = await w.db.scalar(select(User).where(User.email == "b@example.com"))
    assert b.signup_link_id == w.link.id and b.first_source == b.signup_source

    await register(w, "c@example.com", cookies={service.COOKIE: w.link.code})  # an old browser: the cookie, as before
    c = await w.db.scalar(select(User).where(User.email == "c@example.com"))
    assert c.signup_link_id == w.link.id and c.signup_source == {"kind": "link", "ref": w.link.code}


async def test_funnel_sources_report_and_cost(world):
    w = world
    from app.models import Campaign, TgAccount
    from app.models.enums import CampaignStatus

    await register(w, "p@example.com", {"last": {"kind": "link", "ref": w.link.code}})
    await register(w, "q@example.com", {"last": {"kind": "link", "ref": w.link.code}})
    await register(w, "s@example.com", {"last": {"kind": "search", "source": "google.com", "referrer": "google.com"}})
    p = await w.db.scalar(select(User).where(User.email == "p@example.com"))
    w.db.add_all([
        TgAccount(user_id=p.id, tg_user_id=77, session_enc="x"),
        Campaign(user_id=p.id, name="C", status=CampaignStatus.ACTIVE),
    ])  # fmt: skip
    await ensure_default_plans(w.db)
    plan = await get_plan(w.db, "start")
    for amount, status in ((Decimal("15"), PaymentStatus.PAID), (Decimal("39"), PaymentStatus.PAID),
                           (Decimal("99"), PaymentStatus.PENDING)):  # fmt: skip
        w.db.add(Payment(user_id=p.id, plan_id=plan.id, amount=amount, status=status))
    await w.db.commit()

    r = await w.c.patch(
        f"/api/v1/admin/links/{w.link.id}", json={"cost": "830", "cost_currency": "UAH"}, headers=auth(w.owner)
    )
    body = r.json()
    assert body["cost"] == "830.00" and body["cost_usd"] == "20.00"  # 830 / 41.5
    t = body["totals"]
    assert (t["registrations"], t["verified"], t["connected"], t["launched"], t["paid"]) == (2, 2, 1, 1, 1)
    assert Decimal(t["revenue"]) == Decimal("54")

    r = await w.c.get("/api/v1/admin/links/sources", params={"days": 30}, headers=auth(w.owner))
    report = r.json()
    assert r.status_code == 200, r.text
    rows = {(row["kind"], row["source"]): row for row in report["rows"]}
    link_row = rows[("link", "Channel X, post 12 Nov")]
    assert link_row["registrations"] == 2 and Decimal(link_row["revenue"]) == 54 and link_row["cost_usd"] == "20.00"
    assert rows[("search", "google.com")]["registrations"] == 1
    assert ("unknown", None) in rows  # the users created directly (before ADR-054)
    assert report["total"]["registrations"] == sum(row["registrations"] for row in report["rows"])

    r = await w.c.put("/api/v1/admin/links/rate", json={"uah_per_usd": "40"}, headers=auth(w.owner))
    assert Decimal(r.json()["uah_per_usd"]) == 40
    r = await w.c.get("/api/v1/admin/links", headers=auth(w.owner))
    assert r.json()[0]["cost_usd"] == "20.75"
    r = await w.c.patch(f"/api/v1/admin/links/{w.link.id}", json={"clear_cost": True}, headers=auth(w.owner))
    assert r.json()["cost"] is None and r.json()["cost_usd"] is None
    assert (await w.c.get("/api/v1/admin/links/sources", headers=auth(w.user))).status_code == 403
    card = (await w.c.get(f"/api/v1/admin/users/{p.id}", headers=auth(w.owner))).json()
    assert card["signup_link"] == "Channel X, post 12 Nov" and card["signup_source"]["kind"] == "link"
