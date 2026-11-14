"""How background jobs started from the panel are going (the panel follows them instead of making the user reload)."""

from typing import Annotated

from arq.jobs import Job, JobStatus
from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, RedisDep
from app.schemas.jobs import JobStateOut

router = APIRouter(prefix="/jobs", tags=["jobs"])

MAX_IDS = 100


async def _state(redis, job_id: str) -> JobStateOut:
    job = Job(job_id, redis)
    status = await job.status()
    if status in (JobStatus.queued, JobStatus.deferred):
        return JobStateOut(job_id=job_id, state="queued")
    if status == JobStatus.in_progress:
        return JobStateOut(job_id=job_id, state="running")
    if status == JobStatus.complete:
        try:
            info = await job.result_info()
        except Exception:  # noqa: BLE001 - a result that cannot be read still means it finished
            return JobStateOut(job_id=job_id, state="done")
        result = None if info is None or info.result is None else str(info.result)[:200]
        failed = info is not None and (not info.success or bool(result and result.startswith("failed")))
        return JobStateOut(job_id=job_id, state="failed" if failed else "done", result=result)
    return JobStateOut(job_id=job_id, state="gone")


@router.get("")
async def job_states(
    user: CurrentUser, redis: RedisDep, ids: Annotated[list[str], Query(max_length=MAX_IDS)]
) -> list[JobStateOut]:
    """The state of the user's own jobs (`jobs` of an action's answer). Someone else's job id is simply `gone`."""
    out: list[JobStateOut] = []
    for job_id in dict.fromkeys(ids):
        owner = await redis.get(f"jobtrack:{job_id}")
        mine = owner is not None and int(owner) == user.id
        out.append(await _state(redis, job_id) if mine else JobStateOut(job_id=job_id, state="gone"))
    return out
