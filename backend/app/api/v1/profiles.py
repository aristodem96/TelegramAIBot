from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.api.deps import CurrentUser, Db, Paging, get_throttle
from app.api.errors import ApiError, NotFound
from app.api.limits import check_ai_rate
from app.api.naming import account_name
from app.core import tg_limits
from app.models import ProfileBatch, ProfileItem, TgAccount
from app.models.enums import ProfileBatchStatus, ProfileItemStatus
from app.schemas.common import Page
from app.schemas.profiles import (
    AiProfileIn,
    BatchCreate,
    BatchDetail,
    BatchOut,
    ItemOut,
    ItemProblemOut,
    ItemUpdate,
)
from app.services.ai import profiles as ai_profiles
from app.services.auth import Throttle
from app.services.telegram import profiles

router = APIRouter(prefix="/profiles", tags=["profiles"])

_TEXT_FIELDS = profiles.FIELDS


async def _batch(db: Db, user_id: int, batch_id: int) -> ProfileBatch:
    batch = await db.get(ProfileBatch, batch_id)
    if batch is None or batch.user_id != user_id:
        raise NotFound("Batch")
    return batch


def _fields(batch: ProfileBatch) -> list[str]:
    out = [f for f in _TEXT_FIELDS if any(getattr(i, f) is not None for i in batch.items)]
    if any(i.avatar_media_id or i.remove_photo_id for i in batch.items):
        out.append("avatar")
    return out


async def _reverted_by(db: Db, batch_ids: list[int]) -> dict[int, int]:
    if not batch_ids:
        return {}
    rows = await db.execute(
        select(ProfileBatch.reverts_batch_id, func.max(ProfileBatch.id))
        .where(ProfileBatch.reverts_batch_id.in_(batch_ids))
        .group_by(ProfileBatch.reverts_batch_id)
    )
    return {reverted: by for reverted, by in rows}


def _summary(batch: ProfileBatch, reverted_by: dict[int, int]) -> dict:  # type: ignore[type-arg]
    counts = {s: sum(1 for i in batch.items if i.status == s) for s in ProfileItemStatus}
    done = counts[ProfileItemStatus.DONE]
    return dict(
        id=batch.id,
        status=batch.status,
        note=batch.note,
        reverts_batch_id=batch.reverts_batch_id,
        reverted_by_batch_id=reverted_by.get(batch.id),
        created_at=batch.created_at,
        fields=_fields(batch),
        total=len(batch.items),
        pending=counts[ProfileItemStatus.PENDING],
        done=done,
        failed=counts[ProfileItemStatus.FAILED],
        skipped=counts[ProfileItemStatus.SKIPPED],
        warnings=sum(1 for i in batch.items if i.status == ProfileItemStatus.DONE and i.error_code),
        can_rollback=batch.status == ProfileBatchStatus.DONE and done > 0 and batch.id not in reverted_by,
    )


async def _accounts(db: Db, batch: ProfileBatch) -> dict[int, TgAccount]:
    ids = [i.account_id for i in batch.items]
    return {a.id: a for a in await db.scalars(select(TgAccount).where(TgAccount.id.in_(ids)))} if ids else {}


async def _detail(db: Db, batch: ProfileBatch) -> BatchDetail:
    accounts = await _accounts(db, batch)
    reverted_by = await _reverted_by(db, [batch.id])
    draft = batch.status == ProfileBatchStatus.DRAFT
    items, problem_total = [], 0
    for i in batch.items:
        a = accounts[i.account_id]
        found = [ItemProblemOut(field=f, code=c, limit=n) for f, c, n in profiles.problem_list(i, a)] if draft else []  # type: ignore[arg-type]
        problem_total += len(found)
        items.append(
            ItemOut(
                id=i.id,
                account_id=a.id,
                account_name=account_name(a),
                account_username=a.username,
                account_first_name=a.first_name,
                account_status=a.status,
                is_premium=a.is_premium,
                bio_limit=tg_limits.bio_limit(a.is_premium),
                status=i.status,
                first_name=i.first_name,
                last_name=i.last_name,
                bio=i.bio,
                username=i.username,
                avatar_media_id=i.avatar_media_id,
                old_first_name=i.old_first_name,
                old_last_name=i.old_last_name,
                old_bio=i.old_bio,
                old_username=i.old_username,
                scheduled_at=i.scheduled_at,
                applied_at=i.applied_at,
                attempts=i.attempts,
                error_code=i.error_code,
                error_text=i.error_text,
                problems=found,
            )
        )
    return BatchDetail(**_summary(batch, reverted_by), items=items, problems_count=problem_total)


# ---- history ----


@router.get("/batches")
async def list_batches(
    user: CurrentUser,
    db: Db,
    paging: Paging,
    status: Annotated[list[ProfileBatchStatus] | None, Query()] = None,
    account_id: Annotated[int | None, Query(description="Only batches that include this account")] = None,
) -> Page[BatchOut]:
    """Batches from the newest: drafts, running, finished and rollbacks."""
    where = [ProfileBatch.user_id == user.id]
    if status:
        where.append(ProfileBatch.status.in_(status))
    if account_id is not None:
        where.append(ProfileBatch.id.in_(select(ProfileItem.batch_id).where(ProfileItem.account_id == account_id)))
    total = await db.scalar(select(func.count()).select_from(ProfileBatch).where(*where)) or 0
    batches = list(
        await db.scalars(
            select(ProfileBatch)
            .where(*where)
            .order_by(ProfileBatch.id.desc())
            .limit(paging.limit)
            .offset(paging.offset)
        )
    )
    reverted_by = await _reverted_by(db, [b.id for b in batches])
    return Page[BatchOut](
        items=[BatchOut(**_summary(b, reverted_by)) for b in batches],
        total=total,
        limit=paging.limit,
        offset=paging.offset,
    )


@router.get("/batches/{batch_id}")
async def get_batch(batch_id: int, user: CurrentUser, db: Db) -> BatchDetail:
    """Every account of the batch: new values, the old ones (after applying), result, and problems of a draft."""
    return await _detail(db, await _batch(db, user.id, batch_id))


# ---- draft ----


@router.post("/batches", status_code=201)
async def create_batch(
    body: BatchCreate, user: CurrentUser, db: Db, throttle: Annotated[Throttle, Depends(get_throttle)]
) -> BatchDetail:
    """A draft for the accounts from templates (or filled by AI) and avatars; nothing is changed in Telegram until
    `apply`. With `ai`, names and bio are written by AI (a few seconds, up to a minute for 100 accounts)."""
    if body.ai is not None:
        await check_ai_rate(user.id, throttle, db)
    templates = {f: v for f, v in body.templates.model_dump().items() if v}
    batch = await profiles.create_batch(
        db, user.id, body.account_ids, templates=templates, variables=dict(body.variables), note=body.note
    )
    if body.ai is not None:
        await ai_profiles.ai_fill(
            db, batch, body.ai.description, language=body.ai.language, with_username=body.ai.with_username
        )
    if body.avatar_media_ids:
        await profiles.assign_avatars(db, batch, body.avatar_media_ids)
    await db.commit()
    return await _detail(db, batch)


@router.post("/batches/{batch_id}/ai-fill")
async def ai_fill_batch(
    batch_id: int,
    body: AiProfileIn,
    user: CurrentUser,
    db: Db,
    throttle: Annotated[Throttle, Depends(get_throttle)],
) -> BatchDetail:
    """Writes names and bio of the draft again by AI (replaces what is in the table)."""
    batch = await _batch(db, user.id, batch_id)
    await check_ai_rate(user.id, throttle, db)
    await ai_profiles.ai_fill(db, batch, body.description, language=body.language, with_username=body.with_username)
    await db.commit()
    return await _detail(db, batch)


@router.patch("/batches/{batch_id}/items/{item_id}")
async def update_item(batch_id: int, item_id: int, body: ItemUpdate, user: CurrentUser, db: Db) -> BatchDetail:
    """Edits cells of the preview. Only the sent fields change."""
    batch = await _batch(db, user.id, batch_id)
    for field in body.model_fields_set:
        if field == "avatar_media_id":
            await profiles.set_avatar(db, batch, item_id, body.avatar_media_id)
        else:
            await profiles.set_value(db, batch, item_id, field, getattr(body, field))
    await db.commit()
    return await _detail(db, batch)


@router.delete("/batches/{batch_id}", status_code=204)
async def delete_draft(batch_id: int, user: CurrentUser, db: Db) -> None:
    """Throws a draft away. Applied batches stay in the history."""
    await profiles.delete_draft(db, await _batch(db, user.id, batch_id))
    await db.commit()


# ---- apply, cancel, rollback ----


@router.post("/batches/{batch_id}/apply")
async def apply_batch(batch_id: int, user: CurrentUser, db: Db) -> BatchDetail:
    """Queues the draft: the worker changes the accounts one after another with a pause (FloodWait-safe). 422
    `PROFILE_HAS_PROBLEMS` when a cell is invalid (the draft shows where)."""
    batch = await _batch(db, user.id, batch_id)
    if batch.status == ProfileBatchStatus.DRAFT and not any(
        any(getattr(i, f) is not None for f in _TEXT_FIELDS) or i.avatar_media_id for i in batch.items
    ):
        raise ApiError(422, "PROFILE_NOTHING_TO_APPLY", "The draft changes nothing")
    await profiles.start_batch(db, batch)
    await db.commit()
    return await _detail(db, batch)


@router.post("/batches/{batch_id}/cancel")
async def cancel_batch(batch_id: int, user: CurrentUser, db: Db) -> BatchDetail:
    """Stops a running batch: accounts not yet changed are skipped, the changed ones stay (and can be rolled back)."""
    batch = await _batch(db, user.id, batch_id)
    await profiles.cancel_batch(db, batch)
    await db.commit()
    return await _detail(db, batch)


@router.post("/batches/{batch_id}/rollback", status_code=201)
async def rollback_batch(batch_id: int, user: CurrentUser, db: Db) -> BatchDetail:
    """Starts a new batch that brings back the old name, bio, username and photo of every account this batch changed.
    Returns the new batch."""
    batch = await _batch(db, user.id, batch_id)
    if batch.status != ProfileBatchStatus.DONE:
        raise ApiError(409, "PROFILE_NOT_ROLLBACKABLE", "Only a finished batch can be rolled back")
    if (await _reverted_by(db, [batch.id])).get(batch.id):
        raise ApiError(409, "PROFILE_ALREADY_ROLLED_BACK", "This batch is already rolled back")
    revert = await profiles.rollback_batch(db, batch)
    await db.commit()
    return await _detail(db, revert)
