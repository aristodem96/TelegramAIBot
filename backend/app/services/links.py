"""Tracked links for the project's own advertising (admin area): record a visit, read the statistics.

Privacy: no IP address and no cookie id is stored. A visitor is a keyed hash of the IP and the browser string (enough to
count unique visitors, not to find a person); link previews and crawlers are recognised and counted apart."""

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import Date, cast, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import LinkVisit, Payment, TrackedLink, User
from app.models.enums import PaymentStatus
from app.services.errors import ServiceError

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


async def totals(db: AsyncSession, link_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Clicks, unique visitors, bot hits, last visit, registrations and paying users of each link."""
    out = {
        i: {"clicks": 0, "unique": 0, "bots": 0, "last_visit": None, "registrations": 0, "paid": 0} for i in link_ids
    }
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
    regs = await db.execute(
        select(User.signup_link_id, func.count()).where(User.signup_link_id.in_(link_ids)).group_by(User.signup_link_id)
    )
    for link_id, count in regs:
        out[link_id]["registrations"] = count
    paid = await db.execute(
        select(User.signup_link_id, func.count(distinct(User.id)))
        .join(Payment, Payment.user_id == User.id)
        .where(User.signup_link_id.in_(link_ids), Payment.status == PaymentStatus.PAID)
        .group_by(User.signup_link_id)
    )
    for link_id, count in paid:
        out[link_id]["paid"] = count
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
