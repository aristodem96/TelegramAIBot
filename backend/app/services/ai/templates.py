"""Saved AI generation tasks (AiTemplate): create, list, delete, generate posts from a template."""

import anthropic
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AiTemplate
from app.services.ai.emoji import user_premium_emoji
from app.services.ai.generator import (
    MAX_TASK_LENGTH,
    MAX_VARIANTS,
    AiError,
    GenerationResult,
    generate_posts,
    record_usage,
)

MAX_BRAND_LENGTH = 8000


def _check(task: str, brand: str | None) -> tuple[str, str | None]:
    task, brand = task.strip(), (brand or "").strip() or None
    if not task:
        raise AiError("EMPTY_TASK", "Task is empty")
    if len(task) > MAX_TASK_LENGTH:
        raise AiError("TASK_TOO_LONG", f"Task is longer than {MAX_TASK_LENGTH} characters")
    if brand and len(brand) > MAX_BRAND_LENGTH:
        raise AiError("BRAND_TOO_LONG", f"Brand description is longer than {MAX_BRAND_LENGTH} characters")
    return task, brand


async def create_template(
    db: AsyncSession,
    user_id: int,
    name: str,
    task: str,
    *,
    brand: str | None = None,
    variants: int = 3,
    with_media: bool = False,
    premium_emoji: bool = False,
) -> AiTemplate:
    task, brand = _check(task, brand)
    template = AiTemplate(user_id=user_id, name=name.strip()[:255] or "Template", task=task, brand=brand,
                          variants=max(1, min(variants, MAX_VARIANTS)), with_media=with_media,
                          premium_emoji=premium_emoji)  # fmt: skip
    db.add(template)
    await db.flush()
    return template


async def update_template(
    template: AiTemplate,
    *,
    name: str | None = None,
    task: str | None = None,
    brand: str | None = ...,  # type: ignore[assignment]  # Ellipsis = unchanged, None = clear
    variants: int | None = None,
    with_media: bool | None = None,
    premium_emoji: bool | None = None,
) -> AiTemplate:
    """Change the given parts of a template; what is not given stays."""
    new_task, new_brand = _check(task if task is not None else template.task, template.brand if brand is ... else brand)
    template.task, template.brand = new_task, new_brand
    if name is not None:
        template.name = name.strip()[:255] or template.name
    if variants is not None:
        template.variants = max(1, min(variants, MAX_VARIANTS))
    if with_media is not None:
        template.with_media = with_media
    if premium_emoji is not None:
        template.premium_emoji = premium_emoji
    return template


async def list_templates(db: AsyncSession, user_id: int) -> list[AiTemplate]:
    return list(await db.scalars(select(AiTemplate).where(AiTemplate.user_id == user_id).order_by(AiTemplate.id)))


async def get_template(db: AsyncSession, user_id: int, template_id: int) -> AiTemplate:
    template = await db.get(AiTemplate, template_id)
    if template is None or template.user_id != user_id:
        raise AiError("TEMPLATE_NOT_FOUND", f"Template #{template_id} not found")
    return template


async def delete_template(db: AsyncSession, user_id: int, template_id: int) -> None:
    await db.delete(await get_template(db, user_id, template_id))


async def generate_from_template(
    db: AsyncSession,
    template: AiTemplate,
    *,
    variants: int | None = None,
    client: anthropic.AsyncAnthropic | None = None,
) -> GenerationResult:
    """Posts by the template's task with its brand context (and the owner's Premium emoji if the template allows them);
    tokens are recorded for the template's owner."""
    emoji = await user_premium_emoji(db, template.user_id) if template.premium_emoji else None
    result = await generate_posts(template.task, variants=variants or template.variants, with_media=template.with_media,
                                  brand=template.brand, premium_emoji=emoji, client=client)  # fmt: skip
    await record_usage(db, template.user_id, "generate", result.model, result.usage)
    return result
