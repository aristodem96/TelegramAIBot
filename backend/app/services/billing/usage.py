"""How much of each plan limit the user has used (ADR-026 "Облік")."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AccountChat,
    AiUsage,
    Campaign,
    CampaignRecipient,
    DiscoverySearch,
    JoinItem,
    Publication,
    TgAccount,
)
from app.models.enums import (
    AccountStatus,
    CampaignStatus,
    JoinItemStatus,
    LimitKind,
    PublicationStatus,
    RecipientStatus,
)

# AI requests the user starts themselves; the accounts' conversation (`interaction`) is part of every plan.
AI_LIMITED_KINDS = ("generate", "edit", "profile", "persona", "campaign_chat", "auto_reply")
AI_WINDOW = timedelta(days=30)
PUBLICATIONS_WINDOW = timedelta(hours=24)
SEARCHES_WINDOW = timedelta(hours=24)


async def count_accounts(db: AsyncSession, user_id: int) -> int:
    return (
        await db.scalar(
            select(func.count())
            .select_from(TgAccount)
            .where(TgAccount.user_id == user_id, TgAccount.status != AccountStatus.DISCONNECTED)
        )
        or 0
    )


async def chats_of_account(db: AsyncSession, account_id: int) -> int:
    """Groups in the account's pool plus joins still waiting in the queue."""
    joined = await db.scalar(
        select(func.count()).select_from(AccountChat).where(AccountChat.account_id == account_id, AccountChat.is_member)
    )
    queued = await db.scalar(
        select(func.count())
        .select_from(JoinItem)
        .where(JoinItem.account_id == account_id, JoinItem.status == JoinItemStatus.PENDING)
    )
    return (joined or 0) + (queued or 0)


async def max_chats_per_account(db: AsyncSession, user_id: int) -> int:
    """The busiest account (what the plan limit is compared with)."""
    members = (
        select(AccountChat.account_id, func.count().label("n"))
        .join(TgAccount, TgAccount.id == AccountChat.account_id)
        .where(TgAccount.user_id == user_id, AccountChat.is_member)
        .group_by(AccountChat.account_id)
    )
    return await db.scalar(select(func.coalesce(func.max(members.subquery().c.n), 0))) or 0


async def count_publications(db: AsyncSession, user_id: int, now: datetime | None = None) -> int:
    since = (now or datetime.now(UTC)) - PUBLICATIONS_WINDOW
    return (
        await db.scalar(
            select(func.count())
            .select_from(Publication)
            .where(
                Publication.user_id == user_id,
                Publication.status == PublicationStatus.SENT,
                Publication.sent_at >= since,
            )
        )
        or 0
    )


async def count_ai_generations(db: AsyncSession, user_id: int, now: datetime | None = None) -> int:
    since = (now or datetime.now(UTC)) - AI_WINDOW
    return (
        await db.scalar(
            select(func.count())
            .select_from(AiUsage)
            .where(AiUsage.user_id == user_id, AiUsage.kind.in_(AI_LIMITED_KINDS), AiUsage.created_at >= since)
        )
        or 0
    )


async def count_active_campaigns(db: AsyncSession, user_id: int) -> int:
    return (
        await db.scalar(
            select(func.count())
            .select_from(Campaign)
            .where(Campaign.user_id == user_id, Campaign.status == CampaignStatus.ACTIVE)
        )
        or 0
    )


async def count_searches(db: AsyncSession, user_id: int, now: datetime | None = None) -> int:
    """Topic searches started in the last 24 hours (ADR-042)."""
    since = (now or datetime.now(UTC)) - SEARCHES_WINDOW
    return (
        await db.scalar(
            select(func.count())
            .select_from(DiscoverySearch)
            .where(DiscoverySearch.user_id == user_id, DiscoverySearch.created_at >= since)
        )
        or 0
    )


async def count_direct(db: AsyncSession, user_id: int, now: datetime | None = None, *, planned: bool = False) -> int:
    """Private messages to campaign recipients sent in the last 24 hours (ADR-044); with `planned`, the ones already
    given an account and a time count too."""
    since = (now or datetime.now(UTC)) - PUBLICATIONS_WINDOW
    statuses = [RecipientStatus.SENT, RecipientStatus.QUEUED] if planned else [RecipientStatus.SENT]
    return (
        await db.scalar(
            select(func.count())
            .select_from(CampaignRecipient)
            .join(Campaign, Campaign.id == CampaignRecipient.campaign_id)
            .where(
                Campaign.user_id == user_id,
                CampaignRecipient.status.in_(statuses),
                func.coalesce(CampaignRecipient.sent_at, CampaignRecipient.scheduled_at) >= since,
            )
        )
        or 0
    )


async def get_usage(db: AsyncSession, user_id: int, now: datetime | None = None) -> dict[LimitKind, int]:
    return {
        LimitKind.ACCOUNTS: await count_accounts(db, user_id),
        LimitKind.CHATS_PER_ACCOUNT: await max_chats_per_account(db, user_id),
        LimitKind.PUBLICATIONS_PER_DAY: await count_publications(db, user_id, now),
        LimitKind.AI_GENERATIONS: await count_ai_generations(db, user_id, now),
        LimitKind.ACTIVE_CAMPAIGNS: await count_active_campaigns(db, user_id),
        LimitKind.SEARCHES_PER_DAY: await count_searches(db, user_id, now),
        LimitKind.DIRECT_PER_DAY: await count_direct(db, user_id, now),
    }
