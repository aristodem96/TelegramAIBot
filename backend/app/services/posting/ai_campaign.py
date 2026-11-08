"""AI generation in campaigns (ADR-015): every run publishes a fresh post written from the campaign's template.

Posts are prepared ahead (`Campaign.ai_buffer`) by a worker job, so a run never waits for the AI:
- APPROVAL mode (default): generated posts wait for the user's approval; a run without an approved post is postponed.
- AUTO mode: posts that passed the validator are ready at once.
A post is used by one run only (`Post.used_at`)."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

import anthropic
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AiTemplate, Campaign, Post
from app.models.enums import CampaignAiMode, CampaignStatus, LimitKind, PostReview, PostSource
from app.services.ai.generator import MAX_VARIANTS, AiError
from app.services.ai.templates import generate_from_template
from app.services.billing.limits import BillingLimitError, check_limit
from app.services.moderation.stopwords import flag_variants
from app.services.posting.formatting import has_custom_emoji

log = logging.getLogger(__name__)


class AiCampaignError(Exception):
    pass


@dataclass(slots=True)
class AiPostsState:
    ready: int  # approved, not used yet
    pending: int  # waiting for approval


def _now() -> datetime:
    return datetime.now(UTC)


async def posts_state(db: AsyncSession, campaign_id: int) -> AiPostsState:
    rows = await db.execute(
        select(Post.review_status, func.count())
        .where(Post.campaign_id == campaign_id, Post.used_at.is_(None), Post.is_blocked.is_(False))
        .group_by(Post.review_status)
    )
    counts = {status: n for status, n in rows}
    return AiPostsState(ready=counts.get(PostReview.APPROVED, 0), pending=counts.get(PostReview.PENDING, 0))


def posts_needed(campaign: Campaign, state: AiPostsState) -> int:
    """How many posts to generate so that `ai_buffer` are ready or waiting for approval."""
    if campaign.ai_mode == CampaignAiMode.OFF or campaign.ai_template_id is None:
        return 0
    waiting = state.pending if campaign.ai_mode == CampaignAiMode.APPROVAL else 0
    return max(0, campaign.ai_buffer - state.ready - waiting)


async def configure(
    db: AsyncSession,
    campaign: Campaign,
    *,
    template_id: int | None = None,
    mode: CampaignAiMode | None = None,
    buffer: int | None = None,
) -> None:
    if template_id is not None:
        template = await db.get(AiTemplate, template_id)
        if template is None or template.user_id != campaign.user_id:
            raise AiCampaignError(f"Template #{template_id} not found")
        campaign.ai_template_id = template_id
    if mode is not None:
        if mode != CampaignAiMode.OFF and campaign.ai_template_id is None:
            raise AiCampaignError("Choose an AI template for the campaign first")
        campaign.ai_mode = mode
    if buffer is not None:
        campaign.ai_buffer = max(1, min(buffer, 10))


async def generate_campaign_posts(
    db: AsyncSession, campaign: Campaign, *, client: anthropic.AsyncAnthropic | None = None
) -> int:
    """Fill the campaign's buffer of AI posts; invalid variants are dropped. Returns the new posts count. Commits."""
    need = posts_needed(campaign, await posts_state(db, campaign.id))
    if need == 0:
        return 0
    template = await db.get(AiTemplate, campaign.ai_template_id)
    if template is None:
        raise AiCampaignError("The campaign's AI template was deleted")
    result = await generate_from_template(db, template, variants=min(need, MAX_VARIANTS), client=client)
    await flag_variants(db, result.variants)  # a variant with a stop word is dropped like an invalid one
    review = PostReview.APPROVED if campaign.ai_mode == CampaignAiMode.AUTO else PostReview.PENDING
    created = 0
    for variant in result.variants:
        if not variant.ok:
            log.info("Campaign %s: AI variant rejected by the validator", campaign.id)
            continue
        db.add(
            Post(
                user_id=campaign.user_id,
                campaign_id=campaign.id,
                title=f"AI: {template.name}"[:255],
                text=variant.text,
                entities=variant.entities,
                source=PostSource.AI,
                has_premium_content=has_custom_emoji(variant.entities),
                premium_fallback=True,  # accounts without Premium send regular emoji instead
                review_status=review,
            )
        )
        created += 1
    await db.commit()
    return created


async def next_post(db: AsyncSession, campaign: Campaign) -> Post | None:
    """The oldest approved, unused AI post of the campaign (marked used by the caller)."""
    return await db.scalar(
        select(Post)
        .where(
            Post.campaign_id == campaign.id,
            Post.review_status == PostReview.APPROVED,
            Post.used_at.is_(None),
            Post.is_blocked.is_(False),
        )
        .order_by(Post.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )


async def review_posts(db: AsyncSession, user_id: int, post_ids: list[int], *, approve: bool) -> int:
    """Approve or reject generated posts of the user's campaigns. Returns how many changed. Caller commits."""
    posts = await db.scalars(
        select(Post).where(Post.id.in_(post_ids), Post.user_id == user_id, Post.review_status == PostReview.PENDING)
    )
    changed = 0
    for post in posts:
        post.review_status = PostReview.APPROVED if approve else PostReview.REJECTED
        changed += 1
    return changed


async def pending_posts(db: AsyncSession, campaign_id: int) -> list[Post]:
    return list(
        await db.scalars(
            select(Post)
            .where(Post.campaign_id == campaign_id, Post.review_status == PostReview.PENDING, Post.used_at.is_(None))
            .order_by(Post.id)
        )
    )


async def campaigns_to_fill(db: AsyncSession) -> list[int]:
    """Active AI campaigns whose buffer is not full (the worker generates posts for them)."""
    campaigns = await db.scalars(
        select(Campaign).where(
            Campaign.status == CampaignStatus.ACTIVE,
            Campaign.ai_mode != CampaignAiMode.OFF,
            Campaign.ai_template_id.is_not(None),
        )
    )
    return [c.id for c in campaigns if posts_needed(c, await posts_state(db, c.id)) > 0]


async def fill_campaign(db: AsyncSession, campaign_id: int, client: anthropic.AsyncAnthropic | None = None) -> str:
    campaign = await db.get(Campaign, campaign_id)
    if campaign is None or campaign.status != CampaignStatus.ACTIVE or campaign.ai_mode == CampaignAiMode.OFF:
        return "noop"
    try:
        await check_limit(db, campaign.user_id, LimitKind.AI_GENERATIONS)  # the plan's quota (ADR-026)
        created = await generate_campaign_posts(db, campaign, client=client)
    except BillingLimitError as exc:
        await db.rollback()
        return f"blocked {exc.code}"
    except (AiError, AiCampaignError) as exc:
        await db.rollback()
        log.warning("Campaign %s: AI generation failed: %s", campaign_id, exc)
        return f"error {getattr(exc, 'code', type(exc).__name__)}"
    return f"generated {created}"
