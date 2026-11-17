"""Tracked links for the project's own advertising (admin area): record a visit, read the statistics.

Privacy: no IP address and no cookie id is stored. A visitor is a keyed hash of the IP and the browser string (enough to
count unique visitors, not to find a person); link previews and crawlers are recognised and counted apart."""

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import Date, case, cast, distinct, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import ColumnElement

from app.core.config import get_settings
from app.models import Campaign, LinkVisit, Payment, TgAccount, TrackedLink, User
from app.models.enums import CampaignStatus, PaymentStatus
from app.services.errors import ServiceError
from app.services.settings import get_setting, set_setting

CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no look-alike characters
CODE_LENGTH = 8
COOKIE = "tb_ref"
COOKIE_DAYS = 30  # a visitor who registers within a month still counts for the link
DEDUPE_SECONDS = 10  # a double click or a reload is one visit
TARGET_RE = re.compile(r"^/[A-Za-z0-9/_\-.?=&%#+]*$")

_BOT = re.compile(
    r"bot|crawl|spider|preview|slurp|facebookexternalhit|whatsapp|skype|embedly|curl|wget|python|java/|okhttp|"
    r"go-http|httpclient|headless|monitor|uptime|pingdom|lighthouse|vkshare|discord|slack|viber|line/",
    re.IGNORECASE,
)


class LinkError(ServiceError):
    code = "LINK_INVALID"
    kind = "invalid"


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def check_target(target: str) -> str:
    """Only a path of this site: an outside address would make the link an open redirect."""
    target = target.strip() or "/"
    if not TARGET_RE.match(target) or target.startswith("//") or len(target) > 200:
        raise LinkError("The target must be a path of this site, like /register", code="LINK_TARGET_INVALID")
    return target


def parse_agent(agent: str | None) -> tuple[str, str, str, bool]:
    """(device, browser, os, is_bot) from the browser string: a few rules are enough for a marketing view."""
    ua = agent or ""
    if not ua or _BOT.search(ua):
        return "other", "other", "other", True
    low = ua.lower()
    device = (
        "tablet"
        if "ipad" in low or "tablet" in low
        else "mobile"
        if "mobi" in low or "android" in low or "iphone" in low
        else "desktop"
    )
    if "edg/" in low or "edga/" in low or "edgios/" in low:
        browser = "Edge"
    elif "opr/" in low or "opera" in low:
        browser = "Opera"
    elif "firefox" in low or "fxios" in low:
        browser = "Firefox"
    elif "samsungbrowser" in low:
        browser = "Samsung"
    elif "yabrowser" in low:
        browser = "Yandex"
    elif "telegram" in low:
        browser = "Telegram"
    elif "chrome" in low or "crios" in low:
        browser = "Chrome"
    elif "safari" in low:
        browser = "Safari"
    else:
        browser = "other"
    if "windows" in low:
        os_name = "Windows"
    elif "android" in low:
        os_name = "Android"
    elif "iphone" in low or "ipad" in low or "ios" in low:
        os_name = "iOS"
    elif "mac os" in low or "macintosh" in low:
        os_name = "macOS"
    elif "linux" in low or "x11" in low:
        os_name = "Linux"
    else:
        os_name = "other"
    return device, browser, os_name, False


def visitor_hash(ip: str | None, agent: str | None) -> str:
    key = get_settings().jwt_secret.get_secret_value().encode()
    return hmac.new(key, f"{ip or ''}|{agent or ''}".encode(), hashlib.sha256).hexdigest()[:32]


def referrer_host(referer: str | None, own_host: str | None) -> str | None:
    host = urlparse(referer).hostname if referer else None
    if not host or (own_host and host == own_host.split(":")[0]):
        return None  # none, or the site itself
    return host[:120]


def language_of(header: str | None) -> str | None:
    first = (header or "").split(",")[0].split(";")[0].strip().lower()
    return first[:8] or None


async def record_visit(
    db: AsyncSession,
    link: TrackedLink,
    *,
    ip: str | None,
    agent: str | None,
    accept_language: str | None,
    referer: str | None,
    host: str | None,
    country: str | None,
    now: datetime | None = None,
) -> LinkVisit | None:
    """Writes the visit (caller commits). A repeat from the same visitor within a few seconds is not a new visit."""
    now = now or datetime.now(UTC)
    who = visitor_hash(ip, agent)
    previous = await db.execute(
        select(LinkVisit.visited_at, LinkVisit.id)
        .where(LinkVisit.link_id == link.id, LinkVisit.visitor == who)
        .order_by(LinkVisit.id.desc())
        .limit(1)
    )
    last = previous.first()
    if last is not None and (now - last[0]).total_seconds() < DEDUPE_SECONDS:
        return None
    device, browser, os_name, is_bot = parse_agent(agent)
    visit = LinkVisit(
        link_id=link.id, visited_at=now, visitor=who, is_bot=is_bot, device=device, browser=browser, os=os_name,
        language=language_of(accept_language), referrer=referrer_host(referer, host),
        country=(country or "").upper()[:2] if country and country.isalpha() and len(country) == 2 else None,
        user_agent=(agent or "")[:255] or None, new_visitor=last is None,
    )  # fmt: skip
    db.add(visit)
    return visit


# ---- statistics ----


# ---- the funnel of users (ADR-054) ----

FUNNEL_KEYS = ("registrations", "verified", "connected", "launched", "paid", "revenue")


def empty_funnel() -> dict[str, Any]:
    return {k: Decimal(0) if k == "revenue" else 0 for k in FUNNEL_KEYS}


async def funnels(
    db: AsyncSession, keys: list[ColumnElement[Any]], where: list[ColumnElement[bool]]
) -> list[tuple[tuple[Any, ...], dict[str, Any]]]:
    """Registrations → confirmed e-mail → connected an account → started a campaign → paid (+ the sum of paid
    invoices, USDT) of the users matching `where`, grouped by `keys`."""
    revenue = (
        # USDT: a card payment counts as the plan's USDT price (ADR-057)
        select(Payment.user_id, func.sum(func.coalesce(Payment.amount_usdt, Payment.amount)).label("total"))
        .where(Payment.status == PaymentStatus.PAID)
        .group_by(Payment.user_id)
        .subquery()
    )
    verified = or_(User.email_verified_at.is_not(None), User.email.is_(None))
    connected = exists().where(TgAccount.user_id == User.id)
    launched = exists().where(Campaign.user_id == User.id, Campaign.status != CampaignStatus.DRAFT)
    rows = await db.execute(
        select(
            *keys,
            func.count(),
            func.count().filter(verified),
            func.count().filter(connected),
            func.count().filter(launched),
            func.count(revenue.c.total),
            func.coalesce(func.sum(revenue.c.total), 0),
        )
        .select_from(User)
        .outerjoin(revenue, revenue.c.user_id == User.id)
        .where(*where)
        .group_by(*keys)
    )
    out = []
    for row in rows:
        values = row[len(keys) :]
        out.append((tuple(row[: len(keys)]), dict(zip(FUNNEL_KEYS, values, strict=True))))
    return out


async def totals(db: AsyncSession, link_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Clicks, unique visitors, bot hits, last visit and the funnel of the users of each link."""
    out = {i: {"clicks": 0, "unique": 0, "bots": 0, "last_visit": None, **empty_funnel()} for i in link_ids}
    if not link_ids:
        return out
    rows = await db.execute(
        select(
            LinkVisit.link_id,
            func.count().filter(LinkVisit.is_bot.is_(False)),
            func.count(distinct(LinkVisit.visitor)).filter(LinkVisit.is_bot.is_(False)),
            func.count().filter(LinkVisit.is_bot.is_(True)),
            func.max(LinkVisit.visited_at).filter(LinkVisit.is_bot.is_(False)),
        )
        .where(LinkVisit.link_id.in_(link_ids))
        .group_by(LinkVisit.link_id)
    )
    for link_id, clicks, unique, bots, last in rows:
        out[link_id].update(clicks=clicks, unique=unique, bots=bots, last_visit=last)
    for (link_id,), funnel in await funnels(db, [User.signup_link_id], [User.signup_link_id.in_(link_ids)]):
        out[link_id].update(funnel)
    return out


async def _top(db: AsyncSession, link_id: int, column: Any, limit: int = 8) -> list[dict[str, Any]]:
    value = func.coalesce(column, "")
    rows = await db.execute(
        select(value, func.count())
        .where(LinkVisit.link_id == link_id, LinkVisit.is_bot.is_(False))
        .group_by(value)
        .order_by(func.count().desc(), value)
        .limit(limit)
    )
    return [{"value": v or None, "count": c} for v, c in rows]


async def detail(db: AsyncSession, link: TrackedLink, days: int = 30, now: datetime | None = None) -> dict[str, Any]:
    """The statistics page of one link: days, where from, on what, and the latest visits."""
    now = now or datetime.now(UTC)
    since = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    day = cast(LinkVisit.visited_at, Date)
    rows = await db.execute(
        select(day, func.count(), func.count(distinct(LinkVisit.visitor)))
        .where(LinkVisit.link_id == link.id, LinkVisit.is_bot.is_(False), LinkVisit.visited_at >= since)
        .group_by(day)
    )
    by_day = {d: (c, u) for d, c, u in rows}
    series = []
    for i in range(days):
        d = (since + timedelta(days=i)).date()
        clicks, unique = by_day.get(d, (0, 0))
        series.append({"date": d.isoformat(), "clicks": clicks, "unique": unique})
    recent = await db.scalars(
        select(LinkVisit).where(LinkVisit.link_id == link.id).order_by(LinkVisit.id.desc()).limit(30)
    )
    returning = await db.scalar(
        select(func.count()).where(
            LinkVisit.link_id == link.id, LinkVisit.is_bot.is_(False), LinkVisit.new_visitor.is_(False)
        )
    )
    return {
        "totals": (await totals(db, [link.id]))[link.id],
        "returning": returning or 0,
        "series": series,
        "referrers": await _top(db, link.id, LinkVisit.referrer),
        "devices": await _top(db, link.id, LinkVisit.device),
        "browsers": await _top(db, link.id, LinkVisit.browser),
        "systems": await _top(db, link.id, LinkVisit.os),
        "languages": await _top(db, link.id, LinkVisit.language),
        "countries": await _top(db, link.id, LinkVisit.country),
        "recent": list(recent),
    }


async def create_link(db: AsyncSession, admin_id: int, name: str, target: str) -> TrackedLink:
    name = " ".join(name.split())
    if not name:
        raise LinkError("Give the link a name", code="LINK_NAME_REQUIRED")
    for _ in range(5):
        code = new_code()
        if await db.scalar(select(TrackedLink.id).where(TrackedLink.code == code)) is None:
            break
    link = TrackedLink(code=code, name=name[:120], target=check_target(target), created_by=admin_id)
    db.add(link)
    await db.flush()
    return link


async def by_code(db: AsyncSession, code: str) -> TrackedLink | None:
    return await db.scalar(select(TrackedLink).where(TrackedLink.code == code.lower()))


# ---- where users came from (ADR-054) ----


def with_ref(target: str, code: str) -> str:
    """The target with `ref=<code>`, so the page (the browser) knows which tracked link brought the visitor."""
    path, hash_mark, fragment = target.partition("#")
    joiner = "&" if "?" in path else "?"
    return f"{path}{joiner}ref={code}{hash_mark}{fragment}"


RATE_KEY = "uah_per_usd"
DEFAULT_RATE = Decimal("41.5")


async def uah_per_usd(db: AsyncSession) -> Decimal:
    value = await get_setting(db, RATE_KEY)
    try:
        return Decimal(str(value["rate"])) if value else DEFAULT_RATE
    except (KeyError, ArithmeticError, ValueError):
        return DEFAULT_RATE


async def set_uah_per_usd(db: AsyncSession, rate: Decimal, user_id: int) -> None:
    await set_setting(db, RATE_KEY, {"rate": str(rate)}, user_id)


def cost_usd(link: TrackedLink, rate: Decimal) -> Decimal | None:
    if link.cost is None:
        return None
    value = Decimal(link.cost) if link.cost_currency == "USD" else Decimal(link.cost) / rate
    return value.quantize(Decimal("0.01"))


def _touch(touch: Any) -> dict[str, Any]:
    return touch.model_dump(mode="json", exclude_none=True)


async def attribute(db: AsyncSession, user: User, source: Any | None, cookie_code: str | None) -> None:
    """Credits a new registration (ADR-054): to the last touch the browser kept (its tracked link, if it was one);
    without it, to the link of the `tb_ref` cookie, as before. The first touch is kept too."""
    last = source.last or source.first if source else None
    if last is not None:
        user.signup_source = _touch(last)
        user.first_source = _touch(source.first or last)
        link = await by_code(db, last.ref[:16]) if last.kind == "link" and last.ref else None
        user.signup_link_id = link.id if link is not None else None
        return
    if cookie_code and user.signup_link_id is None:
        link = await by_code(db, cookie_code[:16])
        if link is not None:
            user.signup_link_id = link.id
            user.signup_source = {"kind": "link", "ref": link.code}


def _kind() -> ColumnElement[Any]:
    """The kind of the credited touch; registrations from before ADR-054 are `link` (with a link) or `unknown`."""
    return func.coalesce(
        User.signup_source["kind"].as_string(),
        case((User.signup_link_id.is_not(None), "link"), else_="unknown"),
    )


async def sources(db: AsyncSession, days: int | None, now: datetime | None = None) -> dict[str, Any]:
    """The report «Sources»: the funnel of registrations by kind / source / medium / campaign (a tracked link is its
    own row, named after it, with its cost)."""
    now = now or datetime.now(UTC)
    where = [User.created_at >= now - timedelta(days=days)] if days else []
    keys = [
        _kind(),
        User.signup_source["source"].as_string(),
        User.signup_source["medium"].as_string(),
        User.signup_source["campaign"].as_string(),
        User.signup_link_id,
    ]
    grouped = await funnels(db, keys, where)
    rate = await uah_per_usd(db)
    # A tracked link is one row (its utm marks, if any, do not split it); a paid link with no registrations yet is
    # still there, so its cost counts.
    paid_links = select(TrackedLink).where(TrackedLink.cost.is_not(None))
    if days:
        paid_links = paid_links.where(TrackedLink.created_at >= now - timedelta(days=days))
    link_ids = {key[4] for key, _ in grouped if key[4] is not None}
    links = {link.id: link for link in await db.scalars(paid_links)}
    missing = link_ids - set(links)
    if missing:
        links |= {link.id: link for link in await db.scalars(select(TrackedLink).where(TrackedLink.id.in_(missing)))}
    merged: dict[tuple[Any, ...], dict[str, Any]] = {}
    for (kind, source, medium, campaign, link_id), funnel in grouped:
        link = links.get(link_id)
        if link is not None:
            key: tuple[Any, ...] = ("link", link.id)
            row = {
                "kind": "link",
                "source": link.name,
                "medium": None,
                "campaign": None,
                "cost_usd": cost_usd(link, rate),
            }
        else:
            kind = kind if kind in ("link", "utm", "search", "referral", "direct") else "unknown"
            key = (kind, source, medium, campaign)
            row = {"kind": kind, "source": source, "medium": medium, "campaign": campaign, "cost_usd": None}
        target = merged.setdefault(key, {**row, **empty_funnel()})
        for k in FUNNEL_KEYS:
            target[k] += funnel[k]
    for link in links.values():
        if link.cost is not None:
            merged.setdefault(("link", link.id), {
                "kind": "link", "source": link.name, "medium": None, "campaign": None,
                "cost_usd": cost_usd(link, rate), **empty_funnel(),
            })  # fmt: skip
    rows = list(merged.values())
    total = empty_funnel()
    for row in rows:
        for k in FUNNEL_KEYS:
            total[k] += row[k]
    rows.sort(key=lambda r: (-r["registrations"], -r["revenue"], r["kind"], r["source"] or ""))
    return {"days": days, "uah_per_usd": rate, "total": total, "rows": rows}
