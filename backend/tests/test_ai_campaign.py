from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models import AiTemplate, AiUsage, Campaign, Post, Publication
from app.models.enums import CampaignAiMode, PostReview, PublicationStatus
from app.services.posting import ai_campaign
from app.services.posting.planner import plan_campaign
from tests.test_ai_generator import fake_client
from tests.test_planner import NOW, run, seed


async def ai_seed(db, mode=CampaignAiMode.APPROVAL, buffer=2):
    camp, accounts, chats, posts = await seed(db)
    template = AiTemplate(user_id=camp.user_id, name="Promo", task="Coffee promo", variants=3)
    db.add(template)
    await db.flush()
    await ai_campaign.configure(db, camp, template_id=template.id, mode=mode, buffer=buffer)
    await db.commit()
    return camp, accounts, chats, template


def test_posts_needed() -> None:
    state = ai_campaign.AiPostsState(ready=1, pending=1)
    assert (
        ai_campaign.posts_needed(Campaign(ai_mode=CampaignAiMode.APPROVAL, ai_template_id=1, ai_buffer=3), state) == 1
    )
    assert ai_campaign.posts_needed(Campaign(ai_mode=CampaignAiMode.AUTO, ai_template_id=1, ai_buffer=3), state) == 2
    assert ai_campaign.posts_needed(Campaign(ai_mode=CampaignAiMode.OFF, ai_template_id=1, ai_buffer=3), state) == 0


async def test_configure_needs_own_template(db) -> None:
    camp, *_ = await seed(db)
    with pytest.raises(ai_campaign.AiCampaignError):
        await ai_campaign.configure(db, camp, mode=CampaignAiMode.AUTO)  # no template yet
    with pytest.raises(ai_campaign.AiCampaignError):
        await ai_campaign.configure(db, camp, template_id=999)


async def test_generation_fills_buffer_and_review(db) -> None:
    camp, *_ = await ai_seed(db, mode=CampaignAiMode.APPROVAL, buffer=2)
    created = await ai_campaign.generate_campaign_posts(db, camp, client=fake_client(["<b>One</b>", "<i>broken"]))
    assert created == 1  # the invalid variant is dropped
    (post,) = await ai_campaign.pending_posts(db, camp.id)
    assert post.review_status == PostReview.PENDING and post.premium_fallback and post.source == "ai"
    assert (await db.scalars(select(AiUsage))).one().kind == "generate"
    # one more is generated to fill the buffer (pending posts count towards it)
    assert ai_campaign.posts_needed(camp, await ai_campaign.posts_state(db, camp.id)) == 1

    assert await ai_campaign.review_posts(db, camp.user_id + 1, [post.id], approve=True) == 0  # not the owner
    assert await ai_campaign.review_posts(db, camp.user_id, [post.id], approve=True) == 1
    await db.commit()
    assert (await ai_campaign.posts_state(db, camp.id)).ready == 1


async def test_auto_mode_posts_are_ready(db) -> None:
    camp, *_ = await ai_seed(db, mode=CampaignAiMode.AUTO, buffer=2)
    assert await ai_campaign.generate_campaign_posts(db, camp, client=fake_client(["One", "Two"])) == 2
    assert (await ai_campaign.posts_state(db, camp.id)).ready == 2
    assert await ai_campaign.campaigns_to_fill(db) == []  # buffer full


async def test_run_waits_for_approved_post_then_uses_each_once(db) -> None:
    camp, _, (g, _), _ = await ai_seed(db, mode=CampaignAiMode.APPROVAL)
    scheduled = camp.next_run_at
    r = await plan_campaign(db, camp, NOW)
    assert r.created == 0 and r.skipped == [(0, "AI_POST_NOT_READY")]
    assert camp.next_run_at == scheduled  # postponed, not skipped
    assert await ai_campaign.campaigns_to_fill(db) == [camp.id]

    await ai_campaign.generate_campaign_posts(db, camp, client=fake_client(["First", "Second"]))
    pending = await ai_campaign.pending_posts(db, camp.id)
    await ai_campaign.review_posts(db, camp.user_id, [p.id for p in pending], approve=True)
    await db.commit()

    r1 = await run(db, camp, NOW)
    r_wait = await run(db, camp, NOW + timedelta(minutes=30))  # the chat still waits for the first post
    assert (r_wait.created, r_wait.waiting, r_wait.skipped) == (0, 1, [])
    (await db.scalars(select(Publication))).one().status = PublicationStatus.SENT
    r2 = await run(db, camp, NOW + timedelta(hours=1))
    await db.commit()
    assert r1.created == 1 and r2.created == 1
    pubs = list(await db.scalars(select(Publication).order_by(Publication.id)))
    first, second = (await db.get(Post, pubs[0].post_id)), (await db.get(Post, pubs[1].post_id))
    assert (first.text, second.text) == ("First", "Second")  # a fresh post every run
    assert first.used_at is not None and second.used_at is not None  # the waiting run did not use "Second"
    assert camp.next_run_at == NOW + timedelta(hours=3)  # three runs
