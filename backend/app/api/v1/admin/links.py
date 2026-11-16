"""Tracked links for the owner's own advertising (admin area): make a link, see visits, registrations and payments."""

from decimal import Decimal

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from app.api.deps import Admin, Db, client_ip
from app.api.errors import NotFound
from app.models import TrackedLink
from app.schemas.links import (
    LinkCreate,
    LinkDetailOut,
    LinkOut,
    LinkTotals,
    LinkUpdate,
    RateIn,
    SourcesOut,
    VisitOut,
)
from app.services import links as service
from app.services.events import audit

router = APIRouter(prefix="/links", tags=["admin"])


def _out(link: TrackedLink, totals: dict, rate: Decimal) -> LinkOut:
    return LinkOut(
        id=link.id, code=link.code, name=link.name, target=link.target, is_active=link.is_active,
        created_at=link.created_at, cost=link.cost, cost_currency=link.cost_currency,  # type: ignore[arg-type]
        cost_usd=service.cost_usd(link, rate), totals=LinkTotals(**totals),
    )  # fmt: skip


async def _one(db: Db, link: TrackedLink) -> LinkOut:
    return _out(link, (await service.totals(db, [link.id]))[link.id], await service.uah_per_usd(db))


async def _link(db: Db, link_id: int) -> TrackedLink:
    link = await db.get(TrackedLink, link_id)
    if link is None:
        raise NotFound("Link")
    return link


@router.get("")
async def list_links(admin: Admin, db: Db) -> list[LinkOut]:
    """The links with their numbers. The address to share is `https://<site>/r/<code>`."""
    links = list(await db.scalars(select(TrackedLink).order_by(TrackedLink.id.desc())))
    stats = await service.totals(db, [link.id for link in links])
    rate = await service.uah_per_usd(db)
    return [_out(link, stats[link.id], rate) for link in links]


@router.get("/sources")
async def traffic_sources(
    admin: Admin, db: Db, days: int = Query(default=30, ge=0, le=3650, description="0 = all time")
) -> SourcesOut:
    """Where the users of the period came from (ADR-054): the funnel by kind / source / medium / campaign."""
    return SourcesOut(**await service.sources(db, days or None))


@router.put("/rate")
async def set_rate(body: RateIn, admin: Admin, db: Db, request: Request) -> SourcesOut:
    """The UAH / USD rate the costs are converted at."""
    await service.set_uah_per_usd(db, body.uah_per_usd, admin.id)
    audit(db, admin.id, "admin.link.rate", ip=client_ip(request), rate=str(body.uah_per_usd))
    await db.commit()
    return SourcesOut(**await service.sources(db, 30))


@router.post("", status_code=201)
async def create_link(body: LinkCreate, admin: Admin, db: Db, request: Request) -> LinkOut:
    """422 `LINK_TARGET_INVALID` for anything but a path of this site (no open redirects)."""
    link = await service.create_link(db, admin.id, body.name, body.target)
    link.cost, link.cost_currency = body.cost, body.cost_currency
    audit(db, admin.id, "admin.link.create", "link", link.id, ip=client_ip(request), code=link.code, name=link.name)
    await db.commit()
    await db.refresh(link)
    return await _one(db, link)


@router.get("/{link_id}")
async def get_link(link_id: int, admin: Admin, db: Db, days: int = 30) -> LinkDetailOut:
    link = await _link(db, link_id)
    data = await service.detail(db, link, days=max(1, min(days, 180)))
    return LinkDetailOut(
        link=_out(link, data["totals"], await service.uah_per_usd(db)),
        returning=data["returning"],
        series=data["series"],
        referrers=data["referrers"],
        devices=data["devices"],
        browsers=data["browsers"],
        systems=data["systems"],
        languages=data["languages"],
        countries=data["countries"],
        recent=[VisitOut.model_validate(v) for v in data["recent"]],
    )


@router.patch("/{link_id}")
async def update_link(link_id: int, body: LinkUpdate, admin: Admin, db: Db, request: Request) -> LinkOut:
    link = await _link(db, link_id)
    if body.name is not None:
        link.name = " ".join(body.name.split())[:120] or link.name
    if body.target is not None:
        link.target = service.check_target(body.target)
    if body.is_active is not None:
        link.is_active = body.is_active
    if body.clear_cost:
        link.cost = None
    elif body.cost is not None:
        link.cost = body.cost
    if body.cost_currency is not None:
        link.cost_currency = body.cost_currency
    audit(db, admin.id, "admin.link.update", "link", link.id, ip=client_ip(request), code=link.code)
    await db.commit()
    await db.refresh(link)
    return await _one(db, link)


@router.delete("/{link_id}", status_code=204)
async def delete_link(link_id: int, admin: Admin, db: Db, request: Request) -> None:
    """Removes the link and its visits; users who signed up through it stay, only the mark is dropped."""
    link = await _link(db, link_id)
    audit(db, admin.id, "admin.link.delete", "link", link.id, ip=client_ip(request), code=link.code, name=link.name)
    await db.delete(link)
    await db.commit()
