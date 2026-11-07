"""After the grace period ends, everything that keeps working on its own is paused (ADR-026)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Campaign, InteractionGroup, Subscription
from app.models.enums import CampaignStatus, InteractionGroupStatus
from app.services.interaction.scheduler import pause_group
from app.services.posting.campaigns import pause_campaign


async def pause_expired(db: AsyncSession, now: datetime | None = None) -> tuple[int, int]:
    """Pause running campaigns and interaction groups of users whose subscription is over (also users without one).
    Returns (campaigns, groups). Resuming is the user's choice after paying. Caller commits."""
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(days=get_settings().billing_grace_days)
    # Users that still run: a subscription whose end plus grace is in the future.
    running = select(Subscription.user_id).where(Subscription.active_until > cutoff)
    campaigns = list(
        await db.scalars(
            select(Campaign).where(Campaign.status == CampaignStatus.ACTIVE, Campaign.user_id.not_in(running))
        )
    )
    for campaign in campaigns:
        await pause_campaign(db, campaign)
    groups = list(
        await db.scalars(
            select(InteractionGroup).where(
                InteractionGroup.status == InteractionGroupStatus.ACTIVE, InteractionGroup.user_id.not_in(running)
            )
        )
    )
    for group in groups:
        await pause_group(db, group)
    return len(campaigns), len(groups)
