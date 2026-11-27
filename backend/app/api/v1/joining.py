from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.api.deps import CurrentUser, Db, Paging, get_owned_or_404, get_preview_store, get_throttle
from app.api.errors import ApiError, NotFound
from app.api.naming import account_name
from app.api.queue import Queue, get_queue
from app.models import JoinItem, JoinTask, TgAccount
from app.models.enums import AccountStatus, JoinItemStatus, JoinTaskStatus
from app.schemas.common import Page
from app.schemas.joining import (
    JoinItemOut,
    PreviewChatOut,
    PreviewItemOut,
    PreviewOut,
    PreviewRequest,
    TaskCreate,
    TaskOut,
)
from app.services.auth import Throttle
from app.services.telegram.join_preview import PreviewState, PreviewStore, new_preview
from app.services.telegram.joiner import cancel_join_task, create_join_task

router = APIRouter(prefix="/joining", tags=["joining"])

PREVIEWS_PER_HOUR = 30  # username lookups have a hard Telegram limit: do not let one user burn the accounts
MAX_JOINS_PER_TASK = 2000


# ---- previews ----


def _preview_out(state: PreviewState) -> PreviewOut:
    return PreviewOut(
        id=state.id,
        account_id=state.account_id,
        finished=state.finished,
        items=[
            PreviewItemOut(
                raw=e.raw,
                link=e.link,
                kind=e.kind,  # type: ignore[arg-type]
                status=e.status,
                title=e.title,
                members_count=e.members_count,
                already=e.already,
                request_needed=e.request_needed,
                chats=[PreviewChatOut(**c) for c in e.chats],
                error_code=e.error_code,
                error_text=e.error_text,
            )
            for e in state.entries
        ],
    )


@router.post("/previews", status_code=201)
async def start_preview(
    body: PreviewRequest,
    user: CurrentUser,
    db: Db,
    queue: Annotated[Queue, Depends(get_queue)],
    store: Annotated[PreviewStore, Depends(get_preview_store)],
    throttle: Annotated[Throttle, Depends(get_throttle)],
) -> PreviewOut:
    """Checks what is behind the links (title, type, members, whether an admin must approve, folder chats) with one
    account. The worker does it; poll `GET /joining/previews/{id}`."""
    account = await get_owned_or_404(db, TgAccount, body.account_id, user.id)
    if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        raise ApiError(409, "ACCOUNT_NOT_ACTIVE", "The account is not connected")
    key = f"throttle:join-preview:{user.id}"
    await throttle.check(key, PREVIEWS_PER_HOUR)
    await throttle.hit(key, 3600)
    state = new_preview(user.id, account.id, body.links)
    await store.save(state)
    if not state.finished:
        await queue.enqueue("join_preview", state.id, account=account.id, job_id=f"join_preview:{state.id}")
    return _preview_out(state)


@router.get("/previews/{preview_id}")
async def get_preview(
    preview_id: str, user: CurrentUser, store: Annotated[PreviewStore, Depends(get_preview_store)]
) -> PreviewOut:
    state = await store.get(preview_id)
    if state is None or state.user_id != user.id:  # expired, unknown or someone else's: the same answer
        raise NotFound("Preview")
    return _preview_out(state)


# ---- tasks ----


async def task_outs(db: Db, tasks: list[JoinTask]) -> list[TaskOut]:
    if not tasks:
        return []
    ids = [t.id for t in tasks]
    counts: dict[int, dict[JoinItemStatus, int]] = {t.id: {} for t in tasks}
    for task_id, status, n in await db.execute(
        select(JoinItem.task_id, JoinItem.status, func.count())
        .where(JoinItem.task_id.in_(ids))
        .group_by(JoinItem.task_id, JoinItem.status)
    ):
        counts[task_id][status] = n
    accounts = dict(
        (
            await db.execute(
                select(JoinItem.task_id, func.count(func.distinct(JoinItem.account_id)))
                .where(JoinItem.task_id.in_(ids))
                .group_by(JoinItem.task_id)
            )
        ).all()
    )
    out = []
    for t in tasks:
        c = counts[t.id]
        out.append(
            TaskOut(
                id=t.id,
                status=t.status,
                links=[hidden.get(link, link) for link in t.links] if (hidden := t.hidden_links or {}) else t.links,
                from_catalog=bool(t.hidden_links),
                interval_seconds=t.interval_seconds,
                chat_filter_count=len(t.chat_filter) if t.chat_filter else None,
                created_at=t.created_at,
                finished_at=t.finished_at,
                accounts_count=accounts.get(t.id, 0),
                total=sum(c.values()),
                pending=c.get(JoinItemStatus.PENDING, 0),
                joined=c.get(JoinItemStatus.JOINED, 0),
                already=c.get(JoinItemStatus.ALREADY, 0),
                requested=c.get(JoinItemStatus.REQUESTED, 0),
                failed=c.get(JoinItemStatus.FAILED, 0),
                skipped=c.get(JoinItemStatus.SKIPPED, 0),
            )
        )
    return out


@router.post("/tasks", status_code=201)
async def create_task(body: TaskCreate, user: CurrentUser, db: Db) -> TaskOut:
    """Accounts x links. The worker joins at the given pace (one account — one join per interval); folders join in one
    step. Chats of new groups are synced after the last join of an account."""
    total = len(set(body.account_ids)) * len(set(body.links))
    if total > MAX_JOINS_PER_TASK:
        raise ApiError(422, "TOO_MANY_JOINS", "Too many joins in one task", {"max": MAX_JOINS_PER_TASK})
    task = await create_join_task(
        db,
        user.id,
        body.account_ids,
        body.links,
        chat_filter=body.chat_filter,
        interval_seconds=body.interval_seconds,
    )
    await db.commit()
    return (await task_outs(db, [task]))[0]


@router.get("/tasks")
async def list_tasks(
    user: CurrentUser,
    db: Db,
    paging: Paging,
    status: Annotated[JoinTaskStatus | None, Query()] = None,
) -> Page[TaskOut]:
    where = [JoinTask.user_id == user.id]
    if status is not None:
        where.append(JoinTask.status == status)
    total = await db.scalar(select(func.count()).select_from(JoinTask).where(*where)) or 0
    tasks = list(
        await db.scalars(
            select(JoinTask).where(*where).order_by(JoinTask.id.desc()).limit(paging.limit).offset(paging.offset)
        )
    )
    return Page[TaskOut](items=await task_outs(db, tasks), total=total, limit=paging.limit, offset=paging.offset)


@router.get("/tasks/{task_id}")
async def get_task(task_id: int, user: CurrentUser, db: Db) -> TaskOut:
    task = await get_owned_or_404(db, JoinTask, task_id, user.id)
    return (await task_outs(db, [task]))[0]


@router.get("/tasks/{task_id}/items")
async def list_task_items(
    task_id: int,
    user: CurrentUser,
    db: Db,
    paging: Paging,
    status: Annotated[list[JoinItemStatus] | None, Query()] = None,
    account_id: Annotated[int | None, Query()] = None,
) -> Page[JoinItemOut]:
    """Progress of every (account, link) pair: planned time, result, error with a code."""
    task = await get_owned_or_404(db, JoinTask, task_id, user.id)
    hidden = task.hidden_links or {}  # catalog entries: the title, never the link (ADR-031)
    where = [JoinItem.task_id == task.id]
    if status:
        where.append(JoinItem.status.in_(status))
    if account_id is not None:
        where.append(JoinItem.account_id == account_id)
    total = await db.scalar(select(func.count()).select_from(JoinItem).where(*where)) or 0
    rows = await db.execute(
        select(JoinItem, TgAccount)
        .join(TgAccount, TgAccount.id == JoinItem.account_id)
        .where(*where)
        .order_by(JoinItem.scheduled_at, JoinItem.id)
        .limit(paging.limit)
        .offset(paging.offset)
    )
    items = [
        JoinItemOut(
            id=i.id,
            account_id=i.account_id,
            account_name=account_name(a),
            link=hidden.get(i.link, i.link),
            kind=i.kind,
            status=i.status,
            scheduled_at=i.scheduled_at,
            done_at=i.done_at,
            title=i.title,
            joined_count=i.joined_count,
            error_code=i.error_code,
            error_text=i.error_text,
            chats=[c.get("title", "") for c in ((i.details or {}).get("chats") or [])],
        )
        for i, a in rows
    ]
    return Page[JoinItemOut](items=items, total=total, limit=paging.limit, offset=paging.offset)


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: int, user: CurrentUser, db: Db) -> TaskOut:
    """Stops the waiting joins (they become `skipped`); joins already done stay."""
    task = await get_owned_or_404(db, JoinTask, task_id, user.id)
    await cancel_join_task(db, task.id)
    await db.refresh(task)
    return (await task_outs(db, [task]))[0]
