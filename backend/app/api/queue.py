"""The job queue of the worker (arq), used by the API to start background work: imports, syncs, @SpamBot checks."""

from typing import Any

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings

from app.api.errors import ApiError
from app.core.config import get_settings
from app.workers import queues

_pool: ArqRedis | None = None
JOB_TRACK_TTL = 3 * 3600


class Queue:
    """`enqueue` hides the arq pool and turns an unreachable Redis into a clean 503."""

    def __init__(self, pool: ArqRedis) -> None:
        self._pool = pool

    async def enqueue(
        self,
        function: str,
        *args: Any,
        account: int | None,
        job_id: str | None = None,
        defer_by: float | None = None,
    ) -> str | None:
        """Queues the job for the worker process of `account` (None: a job of no account; ADR-068) and returns its id
        (the one given: a job that is already queued under it is not queued twice, and following it is the same either
        way)."""
        extra = {} if defer_by is None else {"_defer_by": defer_by}
        try:
            job = await self._pool.enqueue_job(function, *args, _job_id=job_id, **queues.routing(account), **extra)
        except Exception as exc:  # noqa: BLE001 - Redis down, connection reset, ...
            raise ApiError(503, "QUEUE_UNAVAILABLE", "The job queue is not available, try again later") from exc
        return job_id or getattr(job, "job_id", None)

    async def track(self, user_id: int, job_id: str | None) -> None:
        """Remembers whose job it is, so that the panel may ask how it is going (`GET /jobs`) and nobody else may."""
        if job_id is None or not hasattr(self._pool, "set"):
            return
        try:
            await self._pool.set(f"jobtrack:{job_id}", str(user_id), ex=JOB_TRACK_TTL)
        except Exception:  # noqa: BLE001 - the job runs anyway; only the progress display is lost
            pass


async def get_queue() -> Queue:
    global _pool
    if _pool is None:
        try:
            _pool = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
        except Exception as exc:  # noqa: BLE001
            raise ApiError(503, "QUEUE_UNAVAILABLE", "The job queue is not available, try again later") from exc
    return Queue(_pool)
