"""Global tasks of the service owner (ADR-036): only the role `owner`; every change goes to the audit log."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Db, Owner, client_ip
from app.api.errors import ApiError, NotFound
from app.api.naming import account_name
from app.models import OwnerTask, OwnerTaskItem, OwnerTaskRun, Plan, Post, TgAccount, User
from app.models.enums import OwnerContentKind, OwnerItemStatus, OwnerTaskStatus
from app.schemas.owner_tasks import (
    ExecutorsPreview,
    OwnerExecutors,
    OwnerItemOut,
    OwnerOption,
    OwnerRunOut,
    OwnerTaskDetail,
    OwnerTaskIn,
    OwnerTaskOptions,
    OwnerTaskOut,
    StopAllOut,
)
from app.services.events import audit
from app.services.owner_tasks import service
from app.services.owner_tasks.schedule import OwnerScheduleError, next_run_at, validate
from app.services.owner_tasks.targets import TargetError, parse_target
from app.services.telegram.country import country_counts

router = APIRouter(prefix="/owner-tasks", tags=["admin"])

RUNS_SHOWN = 20


def _now() -> datetime:
    return datetime.now(UTC)


async def _task(db: AsyncSession, task_id: int) -> OwnerTask:
    task = await db.get(OwnerTask, task_id)
    if task is None:
        raise NotFound("Owner task")
    return task


def _run_out(run: OwnerTaskRun, counts: dict[int, dict[str, int]]) -> OwnerRunOut:
    out = OwnerRunOut.model_validate(run)
    out.counts = counts.get(run.id, {})
    return out


async def _build(db: AsyncSession, owner: User, body: OwnerTaskIn, task: OwnerTask | None = None) -> OwnerTask:
    try:
        parse_target(body.target_kind, body.target)
    except TargetError as exc:
        raise ApiError(422, exc.code, str(exc)) from exc
    if body.content_kind == OwnerContentKind.POST:
        post = await db.get(Post, body.post_id) if body.post_id else None
        if post is None or post.user_id != owner.id:
            raise ApiError(422, "POST_REQUIRED", "Choose one of your posts")
    elif not (body.ai_task or "").strip():
        raise ApiError(422, "AI_TASK_REQUIRED", "Describe what the AI should write")
    if body.executors.mode == "accounts" and not body.executors.account_ids:
        raise ApiError(422, "NO_EXECUTORS", "Choose at least one account")
    task = task or OwnerTask(created_by=owner.id, runs_count=0)
    data = body.model_dump()
    data["executors"] = body.executors.model_dump()
    data["timezone"] = body.timezone or owner.timezone or "UTC"
    data["target"] = body.target.strip()
    if body.content_kind == OwnerContentKind.POST:
        data.update(ai_task=None, ai_tone=None, ai_language=None, ai_length=None)
    else:
        data["post_id"] = None
    for key, value in data.items():
        setattr(task, key, value)
    try:
        validate(task)
    except OwnerScheduleError as exc:
        raise ApiError(422, "INVALID_SCHEDULE", str(exc)) from exc
    return task


@router.get("/options")
async def owner_task_options(owner: Owner, db: Db) -> OwnerTaskOptions:
    """Plans and phone countries for the executors filter."""
    plans = await db.scalars(select(Plan).order_by(Plan.sort_order, Plan.id))
    countries = await country_counts(db)
    return OwnerTaskOptions(
        plans=[OwnerOption(code=p.code, name=p.name) for p in plans],
        countries=[OwnerOption(code=c.code, name=str(c.accounts)) for c in countries if c.code],
    )


@router.post("/executors/preview")
async def owner_preview_executors(body: OwnerExecutors, owner: Owner, db: Db) -> ExecutorsPreview:
    """How many accounts (and of how many users) the choice gives now; `skipped` cannot write at the moment."""
    return ExecutorsPreview(**await service.preview_executors(db, body.model_dump()))


@router.get("")
async def owner_list_tasks(owner: Owner, db: Db) -> list[OwnerTaskOut]:
    tasks = list(await db.scalars(select(OwnerTask).order_by(OwnerTask.id.desc())))
    last = {
        run.task_id: run
        for run in await db.scalars(
            select(OwnerTaskRun).where(
                OwnerTaskRun.id.in_(select(func.max(OwnerTaskRun.id)).group_by(OwnerTaskRun.task_id))
            )
        )
    }
    counts = await service.run_counts(db, [r.id for r in last.values()])
    out = []
    for task in tasks:
        row = OwnerTaskOut.model_validate(task)
        run = last.get(task.id)
        row.last_run = _run_out(run, counts) if run else None
        out.append(row)
    return out


@router.post("", status_code=201)
async def owner_create_task(body: OwnerTaskIn, owner: Owner, db: Db, request: Request) -> OwnerTaskOut:
    """The task starts at once (a one-time task without a time: within 30 s). 422 `INVALID_TARGET`,
    `POST_REQUIRED`, `AI_TASK_REQUIRED`, `NO_EXECUTORS`, `INVALID_SCHEDULE`."""
    task = await _build(db, owner, body)
    task.status = OwnerTaskStatus.ACTIVE
    now = _now()
    task.next_run_at = next_run_at(task, now)
    if task.next_run_at is None:
        raise ApiError(422, "INVALID_SCHEDULE", "The task would never run: check the dates")
    db.add(task)
    await db.flush()
    audit(db, owner.id, "admin.owner_task.create", "owner_task", task.id, ip=client_ip(request),
          title=task.title, target_kind=task.target_kind.value, target=task.target,
          executors=task.executors, content=task.content_kind.value, schedule=task.schedule_kind.value)  # fmt: skip
    await db.commit()
    return OwnerTaskOut.model_validate(task)


@router.get("/{task_id}")
async def owner_get_task(task_id: int, owner: Owner, db: Db) -> OwnerTaskDetail:
    task = await _task(db, task_id)
    runs = list(
        await db.scalars(
            select(OwnerTaskRun)
            .where(OwnerTaskRun.task_id == task.id)
            .order_by(OwnerTaskRun.id.desc())
            .limit(RUNS_SHOWN)
        )
    )
    counts = await service.run_counts(db, [r.id for r in runs])
    out = OwnerTaskDetail.model_validate(task)
    out.runs = [_run_out(r, counts) for r in runs]
    out.last_run = out.runs[0] if out.runs else None
    return out


@router.put("/{task_id}")
async def owner_update_task(task_id: int, body: OwnerTaskIn, owner: Owner, db: Db, request: Request) -> OwnerTaskOut:
    """Changes apply to the next runs; a run that is going keeps its texts and accounts."""
    task = await _task(db, task_id)
    if task.status in (OwnerTaskStatus.STOPPED, OwnerTaskStatus.DONE):
        raise ApiError(409, "TASK_FINISHED", "A stopped or finished task cannot be changed")
    await _build(db, owner, body, task)
    if task.status == OwnerTaskStatus.ACTIVE:
        task.next_run_at = next_run_at(task, _now())
    audit(db, owner.id, "admin.owner_task.update", "owner_task", task.id, ip=client_ip(request), title=task.title)
    await db.commit()
    return OwnerTaskOut.model_validate(task)


@router.post("/{task_id}/pause")
async def owner_pause_task(task_id: int, owner: Owner, db: Db, request: Request) -> OwnerTaskOut:
    task = await _task(db, task_id)
    if task.status != OwnerTaskStatus.ACTIVE:
        raise ApiError(409, "TASK_NOT_ACTIVE", "Only an active task can be paused")
    service.pause_task(task)
    audit(db, owner.id, "admin.owner_task.pause", "owner_task", task.id, ip=client_ip(request))
    await db.commit()
    return OwnerTaskOut.model_validate(task)


@router.post("/{task_id}/resume")
async def owner_resume_task(task_id: int, owner: Owner, db: Db, request: Request) -> OwnerTaskOut:
    task = await _task(db, task_id)
    if task.status != OwnerTaskStatus.PAUSED:
        raise ApiError(409, "TASK_NOT_PAUSED", "Only a paused task can be resumed")
    service.resume_task(task)
    audit(db, owner.id, "admin.owner_task.resume", "owner_task", task.id, ip=client_ip(request))
    await db.commit()
    return OwnerTaskOut.model_validate(task)


@router.post("/{task_id}/stop")
async def owner_stop_task(task_id: int, owner: Owner, db: Db, request: Request) -> OwnerTaskOut:
    """Stops for good: messages that were not sent yet are cancelled."""
    task = await _task(db, task_id)
    if task.status in (OwnerTaskStatus.STOPPED, OwnerTaskStatus.DONE):
        raise ApiError(409, "TASK_FINISHED", "The task is already over")
    cancelled = await service.stop_task(db, task)
    audit(db, owner.id, "admin.owner_task.stop", "owner_task", task.id, ip=client_ip(request), cancelled=cancelled)
    await db.commit()
    return OwnerTaskOut.model_validate(task)


@router.delete("/{task_id}", status_code=204)
async def owner_delete_task(task_id: int, owner: Owner, db: Db, request: Request) -> None:
    task = await _task(db, task_id)
    if task.status in (OwnerTaskStatus.ACTIVE, OwnerTaskStatus.PAUSED):
        raise ApiError(409, "TASK_NOT_FINISHED", "Stop the task before deleting it")
    audit(db, owner.id, "admin.owner_task.delete", "owner_task", task.id, ip=client_ip(request), title=task.title)
    await db.delete(task)
    await db.commit()


@router.post("/stop-all")
async def owner_stop_all(owner: Owner, db: Db, request: Request) -> StopAllOut:
    """Emergency stop of every global task: nothing more is sent."""
    tasks, items = await service.stop_all(db)
    audit(db, owner.id, "admin.owner_task.stop_all", ip=client_ip(request), tasks=tasks, items=items)
    await db.commit()
    return StopAllOut(tasks=tasks, items=items)


@router.get("/{task_id}/runs/{run_id}/items")
async def owner_run_items(
    task_id: int,
    run_id: int,
    owner: Owner,
    db: Db,
    status: Annotated[OwnerItemStatus | None, Query()] = None,
) -> list[OwnerItemOut]:
    """What every account of a run did: text, link to the message, error."""
    run = await db.get(OwnerTaskRun, run_id)
    if run is None or run.task_id != task_id:
        raise NotFound("Run")
    query = (
        select(OwnerTaskItem, TgAccount, User.email)
        .join(TgAccount, TgAccount.id == OwnerTaskItem.account_id)
        .join(User, User.id == TgAccount.user_id)
        .where(OwnerTaskItem.run_id == run_id)
        .order_by(OwnerTaskItem.offset_seconds, OwnerTaskItem.id)
    )
    if status is not None:
        query = query.where(OwnerTaskItem.status == status)
    return [
        OwnerItemOut(
            id=item.id,
            account_id=account.id,
            account_name=account_name(account),
            account_status=account.status,
            user_id=account.user_id,
            user_email=email,
            status=item.status,
            scheduled_at=item.scheduled_at,
            sent_at=item.sent_at,
            attempts=item.attempts,
            text=item.text,
            joined=item.joined,
            message_link=item.message_link,
            error_code=item.error_code,
            error_text=item.error_text,
        )  # fmt: skip
        for item, account, email in await db.execute(query)
    ]
