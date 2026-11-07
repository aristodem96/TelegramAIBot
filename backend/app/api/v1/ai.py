from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.api.deps import CurrentUser, Db, get_owned_or_404, get_throttle
from app.models import AiTemplate, AiUsage, Post
from app.schemas.ai import (
    EditIn,
    GenerateIn,
    GenerationOut,
    TemplateIn,
    TemplateOut,
    TemplateUpdate,
    UsageByDay,
    UsageByKind,
    UsageOut,
    UsageReport,
    VariantOut,
)
from app.schemas.posts import IssueOut, entities_out
from app.services.ai import templates as template_service
from app.services.ai.emoji import user_premium_emoji
from app.services.ai.generator import GenerationResult, edit_post, generate_posts, record_usage
from app.services.auth import Throttle
from app.services.posting.formatting import to_html, utf16_len

router = APIRouter(prefix="/ai", tags=["ai"])

REQUESTS_PER_HOUR = 60  # a safety net against loops; the tariff limit on tokens comes with billing


def _out(result: GenerationResult) -> GenerationOut:
    u = result.usage
    return GenerationOut(
        model=result.model,
        usage=UsageOut(
            input_tokens=u.input_tokens,
            output_tokens=u.output_tokens,
            cache_read_tokens=u.cache_read_tokens,
            cache_write_tokens=u.cache_write_tokens,
            total=u.total,
        ),
        variants=[
            VariantOut(
                html=v.html,
                text=v.text,
                entities=entities_out(v.entities),
                length=utf16_len(v.text),
                ok=v.ok,
                format_errors=v.format_errors,
                issues=[
                    IssueOut(level=i.level, code=i.code, message=i.message, params=i.params)
                    for i in (v.validation.issues if v.validation else [])
                ],
            )
            for v in result.variants
        ],
    )


async def _limit(user_id: int, throttle: Throttle) -> None:
    key = f"throttle:ai:{user_id}"
    await throttle.check(key, REQUESTS_PER_HOUR)
    await throttle.hit(key, 3600)


# ---- generation and editing ----


@router.post("/generate")
async def generate(
    body: GenerateIn, user: CurrentUser, db: Db, throttle: Annotated[Throttle, Depends(get_throttle)]
) -> GenerationOut:
    """Writes 1–5 variants of a post. Each is parsed and checked against Telegram's limits (those of a regular account,
    so it fits any sender). Nothing is saved: the panel saves the chosen variant as a post. 400 `AI_*` codes tell why
    the AI could not answer."""
    await _limit(user.id, throttle)
    if body.template_id is not None:
        template = await get_owned_or_404(db, AiTemplate, body.template_id, user.id)
        result = await template_service.generate_from_template(db, template, variants=body.variants)
    else:
        emoji = await user_premium_emoji(db, user.id) if body.premium_emoji else None
        result = await generate_posts(
            body.task or "",
            variants=body.variants or 3,
            with_media=body.with_media,
            premium_emoji=emoji,
        )
        await record_usage(db, user.id, "generate", result.model, result.usage)
    await db.commit()
    return _out(result)


@router.post("/edit")
async def edit(
    body: EditIn, user: CurrentUser, db: Db, throttle: Annotated[Throttle, Depends(get_throttle)]
) -> GenerationOut:
    """Rewrites, shortens, expands or translates a post (1–3 versions). Premium emoji of the original are kept; a
    version with invented emoji comes back with `ok: false`. Save a version as a new post with the original's media."""
    await _limit(user.id, throttle)
    if body.post_id is not None:
        post = await get_owned_or_404(db, Post, body.post_id, user.id)
        html, with_media, premium = to_html(post.text, post.entities), bool(post.media), post.has_premium_content
    else:
        html, with_media, premium = body.html or "", body.with_media, '<tg-emoji emoji-id="' in (body.html or "")
    result = await edit_post(
        html,
        body.action,
        language=body.language,
        instruction=body.instruction,
        variants=body.variants,
        with_media=with_media,
        premium=premium,
    )
    await record_usage(db, user.id, "edit", result.model, result.usage)
    await db.commit()
    return _out(result)


# ---- templates ----


@router.get("/templates")
async def list_templates(user: CurrentUser, db: Db) -> list[TemplateOut]:
    return [TemplateOut.model_validate(t) for t in await template_service.list_templates(db, user.id)]


@router.post("/templates", status_code=201)
async def create_template(body: TemplateIn, user: CurrentUser, db: Db) -> TemplateOut:
    template = await template_service.create_template(
        db,
        user.id,
        body.name,
        body.task,
        brand=body.brand,
        variants=body.variants,
        with_media=body.with_media,
        premium_emoji=body.premium_emoji,
    )
    await db.commit()
    return TemplateOut.model_validate(template)


@router.get("/templates/{template_id}")
async def get_template(template_id: int, user: CurrentUser, db: Db) -> TemplateOut:
    return TemplateOut.model_validate(await get_owned_or_404(db, AiTemplate, template_id, user.id))


@router.patch("/templates/{template_id}")
async def update_template(template_id: int, body: TemplateUpdate, user: CurrentUser, db: Db) -> TemplateOut:
    template = await get_owned_or_404(db, AiTemplate, template_id, user.id)
    changes = {k: getattr(body, k) for k in body.model_fields_set}
    await template_service.update_template(template, **changes)
    await db.commit()
    await db.refresh(template)  # `updated_at` is set by the database
    return TemplateOut.model_validate(template)


@router.delete("/templates/{template_id}", status_code=204)
async def delete_template(template_id: int, user: CurrentUser, db: Db) -> None:
    """Campaigns that used the template keep working without AI generation (their template link is cleared)."""
    template = await get_owned_or_404(db, AiTemplate, template_id, user.id)
    await db.delete(template)
    await db.commit()


# ---- token usage ----


@router.get("/usage")
async def usage_report(
    user: CurrentUser,
    db: Db,
    days: Annotated[int, Query(ge=1, le=365, description="Period: the last N days")] = 30,
) -> UsageReport:
    """Tokens the user's AI requests spent in the period: totals, by kind of request, by day (UTC)."""
    since = datetime.now(UTC) - timedelta(days=days)
    total = (
        func.coalesce(AiUsage.input_tokens, 0)
        + func.coalesce(AiUsage.output_tokens, 0)
        + func.coalesce(AiUsage.cache_read_tokens, 0)
        + func.coalesce(AiUsage.cache_write_tokens, 0)
    )
    where = (AiUsage.user_id == user.id, AiUsage.created_at >= since)
    sums = (
        await db.execute(
            select(
                func.count(),
                func.coalesce(func.sum(AiUsage.input_tokens), 0),
                func.coalesce(func.sum(AiUsage.output_tokens), 0),
                func.coalesce(func.sum(AiUsage.cache_read_tokens), 0),
                func.coalesce(func.sum(AiUsage.cache_write_tokens), 0),
            ).where(*where)
        )
    ).one()
    kinds = await db.execute(
        select(AiUsage.kind, func.count(), func.coalesce(func.sum(total), 0))
        .where(*where)
        .group_by(AiUsage.kind)
        .order_by(func.sum(total).desc())
    )
    day = func.date(func.timezone("UTC", AiUsage.created_at))
    daily = await db.execute(
        select(day, func.count(), func.coalesce(func.sum(total), 0)).where(*where).group_by(day).order_by(day)
    )
    requests, inp, out, cache_read, cache_write = (int(v) for v in sums)
    return UsageReport(
        days=days,
        since=since,
        requests=requests,
        input_tokens=inp,
        output_tokens=out,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        total=inp + out + cache_read + cache_write,
        by_kind=[UsageByKind(kind=k, requests=n, tokens=int(t)) for k, n, t in kinds],
        by_day=[UsageByDay(day=d, requests=n, tokens=int(t)) for d, n, t in daily],
    )
