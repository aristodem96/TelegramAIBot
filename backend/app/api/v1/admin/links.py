"""Tracked links for the owner's own advertising (admin area): make a link, see visits, registrations and payments."""

from fastapi import APIRouter, Request
from sqlalchemy import select

from app.api.deps import Admin, Db, client_ip
from app.api.errors import NotFound
from app.models import TrackedLink
from app.schemas.links import LinkCreate, LinkDetailOut, LinkOut, LinkTotals, LinkUpdate, VisitOut
from app.services import links as service
from app.services.events import audit

router = APIRouter(prefix="/links", tags=["admin"])


def _out(link: TrackedLink, totals: dict) -> LinkOut:
    return LinkOut(
        id=link.id, code=link.code, name=link.name, target=link.target, is_active=link.is_active,
        created_at=link.created_at, totals=LinkTotals(**totals),
    )  # fmt: skip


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
    return [_out(link, stats[link.id]) for link in links]


@router.post("", status_code=201)
async def create_link(body: LinkCreate, admin: Admin, db: Db, request: Request) -> LinkOut:
    """422 `LINK_TARGET_INVALID` for anything but a path of this site (no open redirects)."""
    link = await service.create_link(db, admin.id, body.name, body.target)
    audit(db, admin.id, "admin.link.create", "link", link.id, ip=client_ip(request), code=link.code, name=link.name)
    await db.commit()
    await db.refresh(link)
    return _out(link, (await service.totals(db, [link.id]))[link.id])


@router.get("/{link_id}")
async def get_link(link_id: int, admin: Admin, db: Db, days: int = 30) -> LinkDetailOut:
    link = await _link(db, link_id)
    data = await service.detail(db, link, days=max(1, min(days, 180)))
    return LinkDetailOut(
        link=_out(link, data["totals"]),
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
    audit(db, admin.id, "admin.link.update", "link", link.id, ip=client_ip(request), code=link.code)
    await db.commit()
    await db.refresh(link)
    return _out(link, (await service.totals(db, [link.id]))[link.id])


@router.delete("/{link_id}", status_code=204)
async def delete_link(link_id: int, admin: Admin, db: Db, request: Request) -> None:
    """Removes the link and its visits; users who signed up through it stay, only the mark is dropped."""
    link = await _link(db, link_id)
    audit(db, admin.id, "admin.link.delete", "link", link.id, ip=client_ip(request), code=link.code, name=link.name)
    await db.delete(link)
    await db.commit()
