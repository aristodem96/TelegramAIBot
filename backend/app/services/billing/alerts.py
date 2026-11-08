"""Billing problems for the panel (ADR-025, ADR-026): subscription ends soon / has ended, plan limit used up.
Computed for all users at once; `services/analytics/problems.py` turns them into `Problem` rows."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import AccountChat, AiUsage, Campaign, Plan, Publication, Subscription, TgAccount, User
from app.models.enums import (
    AccountStatus,
    CampaignStatus,
    LimitKind,
    ProblemType,
    PublicationStatus,
    SubscriptionState,
)
from app.services.billing.limits import enforced
from app.services.billing.subscription import state_of
from app.services.billing.usage import AI_LIMITED_KINDS, AI_WINDOW, PUBLICATIONS_WINDOW

# Limits that are *used up* at the limit (new work is refused / delayed); stock limits are a problem only when exceeded.
CONSUMED = {LimitKind.PUBLICATIONS_PER_DAY, LimitKind.AI_GENERATIONS}


@dataclass
class BillingFinding:
    user_id: int
    type: ProblemType
    variant: str = ""  # tells apart several problems of one type (the limit kind)
    details: dict[str, Any] = field(default_factory=dict)


async def _counts(db: AsyncSession, query) -> dict[int, int]:
    return {user_id: int(n) for user_id, n in (await db.execute(query)).all()}


async def detect_billing(db: AsyncSession, now: datetime) -> list[BillingFinding]:
    if not enforced():
        return []
    settings = get_settings()
    findings: list[BillingFinding] = []
    rows = (await db.execute(select(Subscription, Plan).join(Plan, Plan.id == Subscription.plan_id))).all()
    running: dict[int, Plan] = {}
    for sub, plan in rows:
        state = state_of(sub, now, settings.billing_grace_days)
        until = sub.active_until
        if state == SubscriptionState.EXPIRED:
            findings.append(BillingFinding(sub.user_id, ProblemType.SUBSCRIPTION_EXPIRED, details={"plan": plan.code}))
            continue
        running[sub.user_id] = plan
        days_left = (until - now).total_seconds() / 86400
        if state == SubscriptionState.GRACE or days_left <= settings.billing_reminder_days:
            findings.append(
                BillingFinding(
                    sub.user_id,
                    ProblemType.SUBSCRIPTION_EXPIRING,
                    details={
                        "state": state.value,
                        "trial": sub.is_trial,
                        "plan": plan.code,
                        "days": max(0, int(days_left + 0.999)),  # whole days, rounded up
                        "active_until": until.isoformat(),
                    },
                )
            )
    if not running:
        return findings

    accounts = await _counts(
        db,
        select(TgAccount.user_id, func.count())
        .where(TgAccount.status != AccountStatus.DISCONNECTED)
        .group_by(TgAccount.user_id),
    )
    campaigns = await _counts(
        db,
        select(Campaign.user_id, func.count())
        .where(Campaign.status == CampaignStatus.ACTIVE)
        .group_by(Campaign.user_id),
    )
    per_account = (
        select(TgAccount.user_id.label("user_id"), func.count().label("n"))
        .join(AccountChat, AccountChat.account_id == TgAccount.id)
        .where(AccountChat.is_member)
        .group_by(TgAccount.id, TgAccount.user_id)
        .subquery()
    )
    chats = await _counts(db, select(per_account.c.user_id, func.max(per_account.c.n)).group_by(per_account.c.user_id))
    sent = await _counts(
        db,
        select(Publication.user_id, func.count())
        .where(Publication.status == PublicationStatus.SENT, Publication.sent_at >= now - PUBLICATIONS_WINDOW)
        .group_by(Publication.user_id),
    )
    ai = await _counts(
        db,
        select(AiUsage.user_id, func.count())
        .where(AiUsage.kind.in_(AI_LIMITED_KINDS), AiUsage.created_at >= now - AI_WINDOW)
        .group_by(AiUsage.user_id),
    )
    usage = {
        LimitKind.ACCOUNTS: accounts,
        LimitKind.CHATS_PER_ACCOUNT: chats,
        LimitKind.ACTIVE_CAMPAIGNS: campaigns,
        LimitKind.PUBLICATIONS_PER_DAY: sent,
        LimitKind.AI_GENERATIONS: ai,
    }
    overrides = {
        user_id: value
        for user_id, value in await db.execute(
            select(User.id, User.limit_overrides).where(User.limit_overrides.is_not(None))
        )
        if value
    }
    for user_id, plan in running.items():
        ent_limits = {
            LimitKind.ACCOUNTS: plan.max_accounts,
            LimitKind.CHATS_PER_ACCOUNT: plan.max_chats_per_account,
            LimitKind.ACTIVE_CAMPAIGNS: plan.max_active_campaigns,
            LimitKind.PUBLICATIONS_PER_DAY: plan.max_publications_per_day,
            LimitKind.AI_GENERATIONS: plan.max_ai_generations,
        }
        own = overrides.get(user_id, {})
        for kind, limit in ent_limits.items():
            limit = own.get(kind.value, limit)
            used = usage[kind].get(user_id, 0)
            if limit is None or used < limit or (kind not in CONSUMED and used == limit):
                continue
            findings.append(
                BillingFinding(
                    user_id,
                    ProblemType.PLAN_LIMIT,
                    variant=kind.value,
                    details={"kind": kind.value, "limit": limit, "used": used, "plan": plan.code},
                )
            )
    return findings
