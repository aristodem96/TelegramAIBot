"""The job queue of the worker (arq), used by the API to start background work: imports, syncs, @SpamBot checks."""

from typing import Any

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings

from app.api.errors import ApiError
from app.core.config import get_settings

_pool: ArqRedis | None = None


class Queue:
    """`enqueue` hides the arq pool and turns an unreachable Redis into a clean 503."""

    def __init__(self, pool: ArqRedis) -> None:
        self._pool = pool

    async def enqueue(
        self, function: str, *args: Any, job_id: str | None = None, defer_by: float | None = None
    ) -> None:
        extra = {} if defer_by is None else {"_defer_by": defer_by}
        try:
            await self._pool.enqueue_job(function, *args, _job_id=job_id, **extra)
        except Exception as exc:  # noqa: BLE001 - Redis down, connection reset, ...
            raise ApiError(503, "QUEUE_UNAVAILABLE", "The job queue is not available, try again later") from exc


async def get_queue() -> Queue:
    global _pool
    if _pool is None:
        try:
            _pool = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
        except Exception as exc:  # noqa: BLE001
            raise ApiError(503, "QUEUE_UNAVAILABLE", "The job queue is not available, try again later") from exc
    return Queue(_pool)
