"""Global statistics of the service (docs/modules/admin.md, section 1): one endpoint per block, so the page loads them
independently. `days` is the period: the last N days up to now."""

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import Db, RedisDep
from app.schemas.admin_stats import (
    AiStats,
    ConnectedAccounts,
    ErrorsStats,
    FinanceStats,
    QueueJobs,
    SystemStats,
    TelegramStats,
    UsersStats,
)
from app.services.admin import stats as service

router = APIRouter(prefix="/stats", tags=["admin"])

Days = Annotated[int, Query(ge=1, le=365, description="The period: the last N days")]


@router.get("/users")
async def admin_users_stats(db: Db, days: Days = 30) -> UsersStats:
    """Users: totals, new, active, by subscription state, registrations per day."""
    return await service.users_stats(db, service.period_of(days))


@router.get("/finance")
async def admin_finance_stats(db: Db, days: Days = 30) -> FinanceStats:
    """Payments, MRR, plan split, new payers / renewals / churn, revenue per day, the latest payments."""
    return await service.finance_stats(db, service.period_of(days))


@router.get("/telegram")
async def admin_telegram_stats(db: Db, days: Days = 30) -> TelegramStats:
    """Accounts by status, Premium, groups in the pool, sends and success rate, sends per day."""
    return await service.telegram_stats(db, service.period_of(days))


@router.get("/errors")
async def admin_errors_stats(db: Db, days: Days = 30) -> ErrorsStats:
    """Top error codes and the users and accounts with the most failed sends."""
    return await service.errors_stats(db, service.period_of(days))


@router.get("/ai")
async def admin_ai_stats(db: Db, days: Days = 30) -> AiStats:
    """AI requests, tokens, estimated cost (USD) and the biggest spenders."""
    return await service.ai_stats(db, service.period_of(days))


@router.get("/system")
async def admin_system_stats(db: Db, redis: RedisDep) -> SystemStats:
    """Now: worker, queue, connected clients, overdue sends, service errors, open problems."""
    return await service.system_stats(db, redis)


@router.get("/system/queue")
async def admin_system_queue(db: Db, redis: RedisDep) -> QueueJobs:
    """What is in the worker's queue now: each job, its account and owner, running / waiting / due later."""
    return await service.queue_jobs(db, redis)


@router.get("/system/clients")
async def admin_system_clients(db: Db, redis: RedisDep) -> ConnectedAccounts:
    """The accounts a worker holds a Telegram connection for, with owners and their queued jobs."""
    return await service.connected_accounts(db, redis)
