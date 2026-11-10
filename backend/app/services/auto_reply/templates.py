"""Auto-reply templates: the user's own section; a campaign picks one (ADR-038). Callers commit."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AutoReplyTemplate, Post
from app.models.enums import AutoReplyMode
from app.services.errors import ServiceError

MAX_POSTS = 5  # text mode: variants sent at random
MAX_INSTRUCTION = 2000
MAX_ABOUT = 4000
MAX_DELAY = 3600


class AutoReplyError(ServiceError):
    code = "AUTO_REPLY_ERROR"


async def _check_posts(db: AsyncSession, user_id: int, post_ids: list[int]) -> list[int]:
    ids = list(dict.fromkeys(post_ids))
    if len(ids) > MAX_POSTS:
        raise AutoReplyError("Too many posts", code="TOO_MANY_POSTS", params={"max": MAX_POSTS})
    if ids:
        owned = set(await db.scalars(select(Post.id).where(Post.id.in_(ids), Post.user_id == user_id)))
        missing = [i for i in ids if i not in owned]
        if missing:
            raise AutoReplyError("Post not found", code="POST_NOT_FOUND", kind="not_found", params={"ids": missing})
    return ids


def _text(value: str | None, limit: int, code: str) -> str | None:
    value = (value or "").strip() or None
    if value and len(value) > limit:
        raise AutoReplyError("The text is too long", code=code, params={"max": limit})
    return value


async def apply(db: AsyncSession, template: AutoReplyTemplate, values: dict[str, Any]) -> AutoReplyTemplate:
    """Set the given fields and check the whole template: a text template needs posts, an AI one an instruction."""
    if "name" in values:
        name = (values["name"] or "").strip()
        if not name:
            raise AutoReplyError("The name is empty", code="TEMPLATE_NAME_REQUIRED")
        template.name = name[:255]
    if values.get("mode") is not None:
        template.mode = AutoReplyMode(values["mode"])
    if values.get("post_ids") is not None:
        template.post_ids = await _check_posts(db, template.user_id, values["post_ids"])
    if "instruction" in values:
        template.instruction = _text(values["instruction"], MAX_INSTRUCTION, "INSTRUCTION_TOO_LONG")
    if "about" in values:
        template.about = _text(values["about"], MAX_ABOUT, "ABOUT_TOO_LONG")
    for field in ("delay_min_seconds", "delay_max_seconds"):
        if values.get(field) is not None:
            if not 0 <= values[field] <= MAX_DELAY:
                raise AutoReplyError(
                    "Delay out of range", code="VALUE_OUT_OF_RANGE", params={"min": 0, "max": MAX_DELAY}
                )
            setattr(template, field, values[field])
    if values.get("skip_contacts") is not None:
        template.skip_contacts = values["skip_contacts"]

    if template.delay_min_seconds > template.delay_max_seconds:
        raise AutoReplyError("The minimum delay is above the maximum", code="DELAY_RANGE")
    if template.mode == AutoReplyMode.TEXT and not template.post_ids:
        raise AutoReplyError("Choose at least one post", code="POSTS_REQUIRED")
    if template.mode == AutoReplyMode.AI and not template.instruction:
        raise AutoReplyError("Write the instruction for the AI", code="INSTRUCTION_REQUIRED")
    return template


async def create(db: AsyncSession, user_id: int, values: dict[str, Any]) -> AutoReplyTemplate:
    template = AutoReplyTemplate(user_id=user_id, name="", mode=AutoReplyMode.TEXT, post_ids=[], delay_min_seconds=60,
                                 delay_max_seconds=240, skip_contacts=True)  # fmt: skip
    await apply(db, template, {"name": values.get("name", "")} | values)
    db.add(template)
    await db.flush()
    return template


async def owned(db: AsyncSession, user_id: int, template_id: int) -> AutoReplyTemplate:
    template = await db.get(AutoReplyTemplate, template_id)
    if template is None or template.user_id != user_id:
        raise AutoReplyError("Auto-reply template not found", code="NOT_FOUND", kind="not_found")
    return template
