"""What the user has running right now, from every part of the service, in one list (the dashboard's "Active tasks").

Everything comes from state that is kept in the database: a topic search, a collection of groups being joined and put
into folders, a join task, an active campaign, a bulk profile change, an import of sessions. Each source is limited, so
the list stays short."""

from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AccountImportBatch,
    AccountImportItem,
    Campaign,
    DiscoverySearch,
    GroupCollection,
    JoinItem,
    JoinTask,
    ProfileBatch,
)
from app.models.enums import (
    CampaignStatus,
    CollectionStatus,
    DiscoveryStatus,
    ImportItemStatus,
    JoinItemStatus,
    JoinTaskStatus,
    ProfileBatchStatus,
    ProfileItemStatus,
)
from app.schemas.tasks import ActiveTaskOut

PER_KIND = 20
_JOINING = (CollectionStatus.JOINING, CollectionStatus.BUILDING, CollectionStatus.SHARING)


async def _join_counts(db: AsyncSession, task_ids: set[int]) -> dict[int, tuple[int, int]]:
    """task id -> (finished, all) of its join items; a pending item is the only one not finished."""
    if not task_ids:
        return {}
    done: dict[int, int] = defaultdict(int)
    total: dict[int, int] = defaultdict(int)
    for task_id, status, n in await db.execute(
        select(JoinItem.task_id, JoinItem.status, func.count())
        .where(JoinItem.task_id.in_(task_ids))
        .group_by(JoinItem.task_id, JoinItem.status)
    ):
        total[task_id] += n
        if status != JoinItemStatus.PENDING:
            done[task_id] += n
    return {t: (done[t], total[t]) for t in task_ids}


def _short_links(links: list[str]) -> str:
    shown = ", ".join(links[:2])
    return shown + (f" +{len(links) - 2}" if len(links) > 2 else "")


async def active_tasks(db: AsyncSession, user_id: int) -> list[ActiveTaskOut]:
    out: list[ActiveTaskOut] = []

    for s in await db.scalars(
        select(DiscoverySearch)
        .where(
            DiscoverySearch.user_id == user_id,
            DiscoverySearch.status.in_([DiscoveryStatus.QUEUED, DiscoveryStatus.RUNNING]),
        )
        .order_by(DiscoverySearch.id.desc())
        .limit(PER_KIND)
    ):
        out.append(
            ActiveTaskOut(
                kind="search", id=s.id, title=s.topic, state=s.status.value, stage=s.stage,
                done=s.progress_done if s.progress_total else None, total=s.progress_total or None,
                started_at=s.created_at, to=f"/discovery?search={s.id}",
            )
        )  # fmt: skip

    collections = list(
        await db.scalars(
            select(GroupCollection)
            .where(GroupCollection.user_id == user_id, GroupCollection.status.in_(_JOINING))
            .order_by(GroupCollection.id.desc())
            .limit(PER_KIND)
        )
    )
    in_collections = {t for c in collections for t in (c.join_task_id, c.share_task_id) if t}
    counts = await _join_counts(db, in_collections)
    for c in collections:
        task_id = c.share_task_id or c.join_task_id  # what is happening now
        done, total = counts.get(task_id, (0, 0)) if task_id else (0, 0)
        out.append(
            ActiveTaskOut(
                kind="collection", id=c.id, title=c.title or c.topic, state=c.status.value,
                done=done if total else None, total=total or None, started_at=c.created_at, to="/discovery",
            )
        )  # fmt: skip

    tasks = list(
        await db.scalars(
            select(JoinTask)
            .where(JoinTask.user_id == user_id, JoinTask.status == JoinTaskStatus.ACTIVE)
            .order_by(JoinTask.id.desc())
            .limit(PER_KIND * 2)
        )
    )
    tasks = [t for t in tasks if t.id not in in_collections][:PER_KIND]  # a collection already shows its own joins
    counts = await _join_counts(db, {t.id for t in tasks})
    for t in tasks:
        done, total = counts.get(t.id, (0, 0))
        title = _short_links(list((t.hidden_links or {}).get(link, link) for link in t.links))
        out.append(
            ActiveTaskOut(
                kind="join", id=t.id, title=title, state="joining", done=done if total else None,
                total=total or None, started_at=t.created_at, to="/joining",
            )
        )  # fmt: skip

    for c in await db.scalars(
        select(Campaign)
        .where(Campaign.user_id == user_id, Campaign.status == CampaignStatus.ACTIVE)
        .order_by(Campaign.next_run_at.asc().nulls_last(), Campaign.id.desc())
        .limit(PER_KIND)
    ):
        out.append(
            ActiveTaskOut(
                kind="campaign", id=c.id, title=c.name, state="active", started_at=c.created_at,
                next_at=c.next_run_at, to=f"/campaigns/{c.id}",
            )
        )  # fmt: skip

    for b in await db.scalars(
        select(ProfileBatch)
        .where(ProfileBatch.user_id == user_id, ProfileBatch.status == ProfileBatchStatus.APPLYING)
        .order_by(ProfileBatch.id.desc())
        .limit(PER_KIND)
    ):
        items = [i.status for i in b.items]
        pending = sum(1 for s in items if s == ProfileItemStatus.PENDING)
        out.append(
            ActiveTaskOut(
                kind="profile", id=b.id, title=b.note or f"#{b.id}", state="applying",
                done=len(items) - pending, total=len(items) or None, started_at=b.created_at,
                to=f"/profiles/{b.id}",
            )
        )  # fmt: skip

    for batch in await db.scalars(
        select(AccountImportBatch)
        .where(
            AccountImportBatch.user_id == user_id,
            AccountImportBatch.id.in_(
                select(AccountImportItem.batch_id).where(AccountImportItem.status == ImportItemStatus.PENDING)
            ),
        )
        .order_by(AccountImportBatch.id.desc())
        .limit(PER_KIND)
    ):
        statuses = [i.status for i in batch.items]
        pending = sum(1 for s in statuses if s == ImportItemStatus.PENDING)
        out.append(
            ActiveTaskOut(
                kind="import", id=batch.id, title=f"{len(statuses)}", state="importing",
                done=len(statuses) - pending, total=len(statuses), started_at=batch.created_at, to="/accounts",
            )
        )  # fmt: skip

    out.sort(key=lambda t: t.started_at, reverse=True)
    return out
