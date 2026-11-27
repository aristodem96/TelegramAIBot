"""Which worker process runs a job (ADR-068).

Every account belongs to one worker process: `account_id % WORKER_SHARDS`. That process keeps the account's Telegram
connection (and its pause between sends), so every job of the account must reach it: each process listens to its own
arq queue, and jobs are queued with the account they work on. Jobs of no account (the schedule's own work, AI texts,
the import of a new account) go to process 0, which also runs the schedule. With one process (the default) this is
arq's usual queue and nothing changes."""

from typing import Any

from arq.constants import default_queue_name

from app.core.config import get_settings


def shards() -> int:
    return get_settings().worker_shards


def shard_of(account_id: int | None) -> int:
    return 0 if account_id is None else account_id % shards()


def queue_name(shard: int) -> str:
    """Process 0 keeps arq's usual name: one process works exactly as before."""
    return default_queue_name if shard == 0 else f"{default_queue_name}:{shard}"


def queue_for(account_id: int | None) -> str:
    return queue_name(shard_of(account_id))


def all_queues() -> list[str]:
    return [queue_name(i) for i in range(shards())]


def this_shard() -> int:
    return get_settings().worker_shard


def owned_here(account_id: int) -> bool:
    """The account belongs to this process: for the jobs that pick accounts themselves."""
    return shard_of(account_id) == this_shard()


def routing(account_id: int | None) -> dict[str, Any]:
    """`enqueue_job` keywords that send a job to the account's process (none with one process: arq's default)."""
    return {} if shards() == 1 else {"_queue_name": queue_for(account_id)}


async def enqueue(redis: Any, function: str, *args: Any, account: int | None, **kwargs: Any) -> Any:
    """Queue a job for the process that owns `account` (None: process 0). arq's job, or None when a job with the same
    `_job_id` is there already."""
    return await redis.enqueue_job(function, *args, **routing(account), **kwargs)
