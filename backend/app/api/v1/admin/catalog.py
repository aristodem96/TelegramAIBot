"""The catalog in the admin area (ADR-031): add links in bulk, check them with service accounts, describe, publish."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import or_, select

from app.api.deps import Admin, Db, client_ip
from app.api.errors import ApiError, NotFound
from app.api.queue import Queue, get_queue
from app.models import CatalogEntry, DiscoveryCandidate, DiscoverySearch, GroupCollection
from app.models.enums import CatalogKind
from app.schemas.catalog import (
    AdminCatalogEntryOut,
    CatalogAddIn,
    CatalogAddOut,
    CatalogCheckIn,
    CatalogEntryUpdate,
    CatalogFromCollectionIn,
    CatalogFromSearchIn,
    CatalogSkipped,
)
from app.services import catalog as service
from app.services.events import audit

router = APIRouter(prefix="/catalog", tags=["admin"])


async def _entry(db: Db, entry_id: int) -> CatalogEntry:
    entry = await db.get(CatalogEntry, entry_id)
    if entry is None:
        raise NotFound("Catalog entry")
    return entry


async def _check(queue: Queue, entry_ids: list[int]) -> None:
    if entry_ids:
        await queue.enqueue("catalog_check", entry_ids, account=None)  # the checkers are picked in process 0 (ADR-068)


@router.get("")
async def admin_list_catalog(
    admin: Admin,
    db: Db,
    state: Annotated[Literal["all", "published", "hidden", "needs_check"], Query()] = "all",
    kind: Annotated[CatalogKind | None, Query()] = None,
    q: Annotated[str, Query(max_length=100)] = "",
) -> list[AdminCatalogEntryOut]:
    query = select(CatalogEntry).order_by(CatalogEntry.id.desc())
    if state == "published":
        query = query.where(CatalogEntry.published.is_(True))
    elif state == "hidden":
        query = query.where(CatalogEntry.published.is_(False))
    elif state == "needs_check":  # a broken link, or nobody could check it
        query = query.where(or_(CatalogEntry.needs_check.is_(True), CatalogEntry.check_error.is_not(None)))
    if kind is not None:
        query = query.where(CatalogEntry.kind == kind)
    rows = [e for e in await db.scalars(query) if service.matches(e, q) or q.strip().lower() in e.link.lower()]
    return [AdminCatalogEntryOut.model_validate(e) for e in rows]


@router.get("/topics")
async def admin_catalog_topics(admin: Admin, db: Db) -> list[str]:
    """Every topic in use (published or not): suggestions for the form."""
    return await service.topics(db, published_only=False)


@router.post("", status_code=201)
async def admin_add_catalog(
    body: CatalogAddIn, admin: Admin, db: Db, request: Request, queue: Annotated[Queue, Depends(get_queue)]
) -> CatalogAddOut:
    """One link per item; new entries are hidden until published and are checked by service accounts at once."""
    result = await service.add_entries(db, body.links, topic=body.topic, tags=body.tags, created_by=admin.id)
    for entry in result.added:
        audit(db, admin.id, "admin.catalog.add", "catalog_entry", entry.id, ip=client_ip(request), link=entry.link)
    await db.commit()
    await _check(queue, [e.id for e in result.added])
    return CatalogAddOut(
        added=[AdminCatalogEntryOut.model_validate(e) for e in result.added],
        skipped=[CatalogSkipped(raw=raw, reason=reason) for raw, reason in result.skipped],  # type: ignore[arg-type]
    )


def _add_out(result: service.AddResult) -> CatalogAddOut:
    return CatalogAddOut(
        added=[AdminCatalogEntryOut.model_validate(e) for e in result.added],
        skipped=[CatalogSkipped(raw=raw, reason=reason) for raw, reason in result.skipped],  # type: ignore[arg-type]
    )


@router.post("/from-search", status_code=201)
async def admin_add_from_search(body: CatalogFromSearchIn, admin: Admin, db: Db, request: Request) -> CatalogAddOut:
    """Groups of the admin's own topic search become hidden entries (title, members and chat id from the search)."""
    search = await db.get(DiscoverySearch, body.search_id)
    if search is None or search.user_id != admin.id:
        raise NotFound("Search")
    ids = list(dict.fromkeys(body.candidate_ids))
    rows = list(
        await db.scalars(
            select(DiscoveryCandidate).where(DiscoveryCandidate.search_id == search.id, DiscoveryCandidate.id.in_(ids))
        )
    )
    if len(rows) != len(ids):
        raise ApiError(404, "CANDIDATE_NOT_FOUND", "Some groups are not in this search")
    rows.sort(key=lambda c: ids.index(c.id))
    result = await service.add_from_candidates(
        db, rows, topic=body.topic or search.topic, language=search.language, created_by=admin.id
    )
    for entry in result.added:
        audit(db, admin.id, "admin.catalog.add", "catalog_entry", entry.id, ip=client_ip(request), link=entry.link,
              source="search", search_id=search.id)  # fmt: skip
    await db.commit()
    return _add_out(result)


@router.post("/from-collection", status_code=201)
async def admin_add_from_collection(
    body: CatalogFromCollectionIn, admin: Admin, db: Db, request: Request, queue: Annotated[Queue, Depends(get_queue)]
) -> CatalogAddOut:
    """The share links of the folders built from a search become hidden folder entries; the check fills their chats."""
    collection = await db.get(GroupCollection, body.collection_id)
    if collection is None or collection.user_id != admin.id:
        raise NotFound("Collection")
    folders = [f for f in collection.folders if f.get("link")]
    if not folders:
        raise ApiError(409, "COLLECTION_NO_LINKS", "The collection has no folder links yet")
    result = service.AddResult([], [])
    for folder in folders:
        one = await service.add_entries(
            db, [folder["link"]], topic=body.topic or collection.topic, tags=[], created_by=admin.id
        )
        for entry in one.added:
            entry.title = entry.title or folder["title"]
        result.added += one.added
        result.skipped += one.skipped
    for entry in result.added:
        audit(db, admin.id, "admin.catalog.add", "catalog_entry", entry.id, ip=client_ip(request), link=entry.link,
              source="collection", collection_id=collection.id)  # fmt: skip
    await db.commit()
    await _check(queue, [e.id for e in result.added])
    return _add_out(result)


@router.post("/check", status_code=202)
async def admin_check_catalog(
    body: CatalogCheckIn, admin: Admin, db: Db, request: Request, queue: Annotated[Queue, Depends(get_queue)]
) -> None:
    """Check the links again (title, members, type, folder chats); the list shows the result in a few seconds."""
    entries = list(await db.scalars(select(CatalogEntry).where(CatalogEntry.id.in_(body.entry_ids))))
    for entry in entries:  # the list shows "being checked" again until the result comes
        entry.check_error, entry.checked_at = None, None
    ids = [e.id for e in entries]
    audit(db, admin.id, "admin.catalog.check", ip=client_ip(request), entries=ids)
    await db.commit()
    await _check(queue, ids)


@router.patch("/{entry_id}")
async def admin_update_catalog(
    entry_id: int, body: CatalogEntryUpdate, admin: Admin, db: Db, request: Request
) -> AdminCatalogEntryOut:
    """Title, description, topic, tags, published. 422 `ENTRY_NOT_CHECKED` when publishing an entry that has no
    title yet or whose link failed."""
    entry = await _entry(db, entry_id)
    sent = body.model_fields_set
    changes: dict[str, object] = {}
    if "title" in sent and body.title is not None:
        entry.title = body.title.strip()
    if "description" in sent:
        entry.description = (body.description or "").strip() or None
    if "topic" in sent:
        entry.topic = service.clean_topic(body.topic)
    if "tags" in sent and body.tags is not None:
        entry.tags = service.clean_tags(body.tags)
    if "published" in sent and body.published is not None and body.published != entry.published:
        if body.published and (entry.needs_check or entry.kind == CatalogKind.UNKNOWN or entry.checked_at is None):
            raise ApiError(422, "ENTRY_NOT_CHECKED", "Check the link before publishing")
        if body.published and not entry.title:
            raise ApiError(422, "ENTRY_NO_TITLE", "Give the entry a title before publishing")
        entry.published = body.published
        changes["published"] = body.published
    action = "admin.catalog." + (("publish" if entry.published else "hide") if "published" in changes else "update")
    audit(db, admin.id, action, "catalog_entry", entry.id, ip=client_ip(request), fields=sorted(sent))
    await db.commit()
    await db.refresh(entry)
    return AdminCatalogEntryOut.model_validate(entry)


@router.delete("/{entry_id}", status_code=204)
async def admin_delete_catalog(entry_id: int, admin: Admin, db: Db, request: Request) -> None:
    """Chats joined from the entry stay; it disappears from the catalog."""
    entry = await _entry(db, entry_id)
    audit(db, admin.id, "admin.catalog.delete", "catalog_entry", entry.id, ip=client_ip(request), link=entry.link)
    await db.delete(entry)
    await db.commit()
