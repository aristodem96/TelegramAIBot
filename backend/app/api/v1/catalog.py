"""The catalog for users (ADR-031): Business plan; links are never returned."""

from typing import Annotated, Literal

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, Db
from app.api.errors import ApiError
from app.api.v1.joining import task_outs
from app.schemas.catalog import CatalogChatOut, CatalogEntryOut, CatalogJoinIn, CatalogOut
from app.schemas.joining import TaskOut
from app.services import catalog as service

router = APIRouter(prefix="/catalog", tags=["catalog"])


@router.get("")
async def get_catalog(
    user: CurrentUser,
    db: Db,
    tab: Annotated[Literal["groups", "folders"], Query()] = "groups",
    topic: Annotated[str | None, Query(max_length=64)] = None,
    q: Annotated[str, Query(max_length=100)] = "",
) -> CatalogOut:
    """Published entries of a tab, filtered by topic and words (title, description, tags). 402 `CATALOG_LOCKED`
    without the Business plan, `SUBSCRIPTION_EXPIRED` when it has ended."""
    await service.require_catalog(db, user.id)
    entries = await service.visible_entries(db, folders=tab == "folders", topic=topic or None, q=q)
    accounts = await service.user_accounts(db, user.id)
    members = await service.memberships(db, [a.id for a in accounts], entries)
    return CatalogOut(
        items=[
            CatalogEntryOut(
                id=e.id,
                kind=e.kind,
                title=e.title or f"#{e.id}",
                description=e.description,
                topic=e.topic,
                tags=e.tags,
                members_count=e.members_count,
                request_needed=e.request_needed,
                chats=[CatalogChatOut(title=c.get("title") or "") for c in e.chats],
                accounts_in=len(service.accounts_in(e, members)),
            )  # fmt: skip
            for e in entries
        ],
        topics=await service.topics(db),
        accounts_total=len(accounts),
    )


@router.post("/join", status_code=201)
async def join_catalog(body: CatalogJoinIn, user: CurrentUser, db: Db) -> TaskOut:
    """A join task of the user's own accounts (progress on /joining, where the entries show by title). Accounts that
    are already in a chat are left out; 422 `ALREADY_JOINED` when nothing is left, `ENTRY_NOT_FOUND`."""
    try:
        task = await service.join_entries(db, user.id, body.entry_ids, body.account_ids, body.interval_seconds)
    except service.CatalogJoinError as exc:
        raise ApiError(422, exc.code, str(exc)) from exc
    await db.commit()
    return (await task_outs(db, [task]))[0]
