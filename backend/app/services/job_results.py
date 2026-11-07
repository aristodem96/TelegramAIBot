"""Results of short worker jobs asked from the panel (Saved Messages list / import ...): the API queues the job and the
panel polls. The result lives in Redis for a while; it is private to the user who asked."""

import json
import secrets
from typing import Any

from redis.asyncio import Redis

RESULT_TTL_SECONDS = 1800
_KEY = "job_result:{}:{}"


class ResultStore:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def create(self, kind: str, user_id: int, **fields: Any) -> str:
        result_id = secrets.token_urlsafe(12)
        await self._save(kind, result_id, {"user_id": user_id, "status": "pending", **fields})
        return result_id

    async def _save(self, kind: str, result_id: str, data: dict[str, Any]) -> None:
        await self._redis.set(_KEY.format(kind, result_id), json.dumps(data), ex=RESULT_TTL_SECONDS)

    async def get(self, kind: str, result_id: str) -> dict[str, Any] | None:
        raw = await self._redis.get(_KEY.format(kind, result_id))
        return None if raw is None else json.loads(raw)

    async def finish(self, kind: str, result_id: str, status: str = "done", **fields: Any) -> None:
        data = await self.get(kind, result_id)
        if data is not None:
            await self._save(kind, result_id, {**data, "status": status, **fields})
