from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from app.api.deps import CurrentUser, Db, RedisDep, get_owned_or_404
from app.api.queue import Queue, get_queue
from app.core.tg_limits import FOLDER_CHATS, FOLDER_CHATS_PREMIUM
from app.models import DiscoveryCandidate, DiscoverySearch, GroupCollection, JoinItem, TgAccount
from app.models.enums import DiscoveryStatus, JoinItemStatus
from app.schemas.discovery import (
    CandidateOut,
    CollectionChatOut,
    CollectionCreate,
    CollectionFolderOut,
    CollectionJoinOut,
    CollectionOut,
    DiscoveryLimitsOut,
    SearchCreate,
    SearchOut,
)
from app.services import discovery as service

router = APIRouter(prefix="/discovery", tags=["discovery"])

RECENT_SEARCHES = 20


async def _search_out(db: Db, user_id: int, search: DiscoverySearch, *, with_candidates: bool) -> SearchOut:
    out = SearchOut.model_validate(search)
    if with_candidates and search.status == DiscoveryStatus.DONE:
        rows = list(
            await db.scalars(
                select(DiscoveryCandidate)
                .where(DiscoveryCandidate.search_id == search.id)
                .order_by(DiscoveryCandidate.score.desc(), DiscoveryCandidate.id)
            )
        )
        have = await service.accounts_in(db, user_id, [r.tg_chat_id for r in rows])
        out.candidates = [
            CandidateOut.model_validate(r).model_copy(
                update={"accounts_in": have[r.tg_chat_id][0], "accounts_total": have[r.tg_chat_id][1]}
            )
            for r in rows
        ]
    return out


@router.get("/limits")
async def get_limits(user: CurrentUser, db: Db, redis: RedisDep) -> DiscoveryLimitsOut:
    """What the plan allows and what is left today, plus the accounts Telegram asked to wait."""
    allowed, used, results = await service.search_limits(db, user.id)
    cooldowns = {}
    for account_id in await db.scalars(select(TgAccount.id).where(TgAccount.user_id == user.id)):
        wait = await service.cooldown_seconds(redis, account_id)
        if wait:
            cooldowns[account_id] = wait
    return DiscoveryLimitsOut(
        searches_per_day=allowed,
        used=used,
        results_limit=results,
        cooldowns=cooldowns,
        folder_chats=FOLDER_CHATS,
        folder_chats_premium=FOLDER_CHATS_PREMIUM,
    )


@router.post("/searches", status_code=201)
async def start_search(
    body: SearchCreate, user: CurrentUser, db: Db, redis: RedisDep, queue: Annotated[Queue, Depends(get_queue)]
) -> SearchOut:
    """Search groups by topic with the chosen account. The worker does it (minutes): poll `GET /searches/{id}`."""
    account = await get_owned_or_404(db, TgAccount, body.account_id, user.id)
    search = await service.start_search(
        db, redis, user.id, account, body.topic, body.min_members, body.fresh, body.mode, kind=body.kind
    )
    await db.commit()
    await queue.enqueue("discovery_search", search.id, account=account.id, job_id=f"discovery:{search.id}")
    return await _search_out(db, user.id, search, with_candidates=False)


@router.get("/searches")
async def list_searches(user: CurrentUser, db: Db) -> list[SearchOut]:
    rows = await db.scalars(
        select(DiscoverySearch)
        .where(DiscoverySearch.user_id == user.id)
        .order_by(DiscoverySearch.id.desc())
        .limit(RECENT_SEARCHES)
    )
    return [await _search_out(db, user.id, s, with_candidates=False) for s in rows]


@router.get("/searches/{search_id}")
async def get_search(search_id: int, user: CurrentUser, db: Db) -> SearchOut:
    search = await get_owned_or_404(db, DiscoverySearch, search_id, user.id)
    return await _search_out(db, user.id, search, with_candidates=True)


# ---- collections ----


async def _collection_outs(db: Db, collections: list[GroupCollection]) -> list[CollectionOut]:
    task_ids = {t for c in collections for t in (c.join_task_id, c.share_task_id) if t}
    counts: dict[int, dict[JoinItemStatus, int]] = {t: {} for t in task_ids}
    if task_ids:
        for task_id, status, n in await db.execute(
            select(JoinItem.task_id, JoinItem.status, func.count())
            .where(JoinItem.task_id.in_(task_ids))
            .group_by(JoinItem.task_id, JoinItem.status)
        ):
            counts[task_id][status] = n
    out = []
    for c in collections:
        task_id = c.share_task_id or c.join_task_id  # what is happening now
        join = None
        if task_id:
            by = counts[task_id]
            pending = by.get(JoinItemStatus.PENDING, 0)
            join = CollectionJoinOut(
                total=sum(by.values()),
                done=sum(by.values()) - pending - by.get(JoinItemStatus.FAILED, 0),
                failed=by.get(JoinItemStatus.FAILED, 0),
            )
        out.append(
            CollectionOut.model_validate(c).model_copy(
                update={
                    "chats": [CollectionChatOut(username=x["username"], title=x["title"]) for x in c.chats],
                    "folders": [CollectionFolderOut(**f) for f in c.folders],
                    "join": join,
                }
            )
        )
    return out


@router.post("/collections", status_code=201)
async def create_collection(body: CollectionCreate, user: CurrentUser, db: Db) -> CollectionOut:
    """The chosen groups: the first account joins them, then the folders are made (AI names them unless a title is
    given) and the other accounts join by the folders' links. Follow it with `GET /discovery/collections/{id}`."""
    search = await get_owned_or_404(db, DiscoverySearch, body.search_id, user.id)
    collection = await service.create_collection(
        db, user.id, search, body.candidate_ids, body.account_ids, body.title, body.folder_id
    )
    await db.commit()
    return (await _collection_outs(db, [collection]))[0]


@router.get("/collections")
async def list_collections(user: CurrentUser, db: Db) -> list[CollectionOut]:
    rows = list(
        await db.scalars(
            select(GroupCollection)
            .where(GroupCollection.user_id == user.id)
            .order_by(GroupCollection.id.desc())
            .limit(RECENT_SEARCHES)
        )
    )
    return await _collection_outs(db, rows)


@router.get("/collections/{collection_id}")
async def get_collection(collection_id: int, user: CurrentUser, db: Db) -> CollectionOut:
    collection = await get_owned_or_404(db, GroupCollection, collection_id, user.id)
    return (await _collection_outs(db, [collection]))[0]
