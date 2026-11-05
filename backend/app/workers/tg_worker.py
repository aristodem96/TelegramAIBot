"""Telegram worker (arq).

Run: arq app.workers.tg_worker.WorkerSettings   (several processes may run in parallel)

- tick (every minute, one run across all workers): plan due campaigns, enqueue due publications.
- publish(publication_id): send through the shared ClientPool, schedule retries and fallbacks.
"""

import logging
import os
import socket
from datetime import UTC, datetime, timedelta
from typing import Any

from arq import Retry, cron
from arq.connections import RedisSettings
from sqlalchemy import or_, select

from app.core.config import get_settings
from app.db.session import SessionFactory
from app.models import Publication, TgAccount
from app.models.enums import PublicationStatus
from app.services.posting.planner import due_campaigns, fallback_publication, plan_campaign
from app.services.telegram.pool import AccountBusy, ClientPool
from app.services.telegram.publisher import Publisher

log = logging.getLogger(__name__)

ENQUEUE_BATCH = 500
BUSY_RETRY_SECONDS = 30
# A publication stuck in PENDING after being enqueued is enqueued again after this delay.
REENQUEUE_AFTER = timedelta(minutes=5)


def _now() -> datetime:
    return datetime.now(UTC)


def publication_job_id(pub: Publication) -> str:
    # One job per publication attempt: arq ignores enqueue with an existing job id -> no duplicates.
    return f"publish:{pub.id}:{pub.attempts}:{int(pub.scheduled_at.timestamp())}"


async def publish(ctx: dict[str, Any], publication_id: int) -> str:
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        pub = await db.get(Publication, publication_id)
        if pub is None or pub.status in (PublicationStatus.SENT, PublicationStatus.SKIPPED):
            return "noop"
        account = await db.get(TgAccount, pub.account_id)
        if account is None:
            return "no account"
        try:
            async with pool.client(account, send=True) as client:
                outcome = await Publisher(db).publish(publication_id, client)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc

        if outcome.account_dead:
            await pool.forget(account.id)
        if outcome.status == PublicationStatus.FAILED and outcome.fallback:
            pub = await db.get(Publication, publication_id)
            if pub is not None:
                replacement = await fallback_publication(db, pub)
                await db.commit()
                if replacement is not None:
                    await ctx["redis"].enqueue_job("publish", replacement.id, _job_id=publication_job_id(replacement))
        return f"{outcome.status.value} {outcome.code or ''}".strip()


async def tick(ctx: dict[str, Any]) -> dict[str, int]:
    now = _now()
    planned = enqueued = 0
    async with SessionFactory() as db:
        for campaign in await due_campaigns(db, now):
            result = await plan_campaign(db, campaign, now)
            planned += result.created
            if result.skipped:
                log.info("Campaign %s skipped targets: %s", campaign.id, result.skipped)
        await db.commit()

        due = await db.scalars(
            select(Publication)
            .where(
                or_(
                    Publication.status == PublicationStatus.RETRY,
                    Publication.status == PublicationStatus.PENDING,
                ),
                Publication.scheduled_at <= now,
            )
            .order_by(Publication.scheduled_at)
            .limit(ENQUEUE_BATCH)
        )
        for pub in due:
            job = await ctx["redis"].enqueue_job("publish", pub.id, _job_id=publication_job_id(pub))
            if job is None and pub.updated_at < now - REENQUEUE_AFTER:
                # previous job for this attempt finished without changing the row (e.g. crash): force a new attempt id
                pub.scheduled_at = now
                job = await ctx["redis"].enqueue_job("publish", pub.id, _job_id=publication_job_id(pub))
            enqueued += job is not None
        await db.commit()
    return {"planned": planned, "enqueued": enqueued}


async def startup(ctx: dict[str, Any]) -> None:
    logging.basicConfig(level=get_settings().log_level)
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    ctx["pool"] = ClientPool(ctx["redis"], worker_id)
    ctx["pool"].start()
    log.info("Telegram worker %s started", worker_id)


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["pool"].close()


class WorkerSettings:
    functions = [publish]
    cron_jobs = [cron(tick, second=0, unique=True, run_at_startup=True)]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 100  # concurrent jobs per process; per-account serialisation is done by the pool
    job_timeout = 300
    max_tries = 5
