"""Post generation with Claude: user task -> N post variants in Telegram-HTML, each run through the post validator."""

import json
from dataclasses import dataclass, field
from typing import Any

import anthropic
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import tg_limits
from app.core.config import get_settings
from app.models import AiUsage
from app.services.posting.formatting import Entity, FormatError, parse_html
from app.services.posting.validator import ValidationResult, validate_post

MAX_VARIANTS = 5
MAX_TASK_LENGTH = 4000
MAX_OUTPUT_TOKENS = 16000

# Stable system prompt: nothing request-specific here, so it can be cached across users.
SYSTEM_PROMPT = """You write posts that will be published in Telegram groups
and in comments under Telegram channel posts.
The user describes what the post is about, its style, tone, length, language, emoji and call to action. Follow the task.

Formatting: Telegram HTML only.
- Allowed tags: <b>, <i>, <u>, <s>, <tg-spoiler>, <a href="https://...">, <code>, <pre>, <blockquote>.
- No other tags: no <p>, <br>, <div>, <span>, <h1>, lists or Markdown. Use plain newlines for line breaks.
- Every tag must be closed. Escape the characters &, < and > in text as &amp;, &lt; and &gt;.
- Regular Unicode emoji are fine. Do not use <tg-emoji>.

Content:
- Write in the language of the task unless the task asks for another language.
- Variants must differ from each other in wording and structure, not only in small details.
- Respect the length limit given in the request; it counts visible text without tags.
- Return only ready-to-publish posts, without titles like "Variant 1" and without comments about them."""

_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {"variants": {"type": "array", "items": {"type": "string"}}},
    "required": ["variants"],
    "additionalProperties": False,
}


class AiError(Exception):
    """AI request failed; `code` is shown to the user (with a translated explanation in the panel)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(slots=True)
class Variant:
    html: str
    text: str = ""
    entities: list[Entity] = field(default_factory=list)
    format_errors: list[str] = field(default_factory=list)
    validation: ValidationResult | None = None

    @property
    def ok(self) -> bool:
        return not self.format_errors and self.validation is not None and self.validation.ok


@dataclass(slots=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens + self.cache_read_tokens + self.cache_write_tokens


@dataclass(slots=True)
class GenerationResult:
    variants: list[Variant]
    usage: Usage
    model: str


def make_client() -> anthropic.AsyncAnthropic:
    key = get_settings().anthropic_api_key
    if key is None:
        raise AiError("AI_NOT_CONFIGURED", "ANTHROPIC_API_KEY is not set")
    return anthropic.AsyncAnthropic(api_key=key.get_secret_value())


def length_limit(with_media: bool) -> int:
    """Use limits of a regular account so the post fits any sender (Premium only extends captions)."""
    limits = tg_limits.REGULAR
    return limits.caption_length if with_media else limits.text_length


def _user_message(task: str, variants: int, limit: int) -> str:
    return (
        f"Task:\n{task.strip()}\n\n"
        f"Write {variants} different variant(s) of the post. "
        f"Each variant must be at most {limit} characters of visible text."
    )


def check_variant(html: str, with_media: bool) -> Variant:
    variant = Variant(html=html.strip())
    try:
        parsed = parse_html(variant.html)
    except FormatError as exc:
        variant.format_errors = list(exc.errors)
        return variant
    variant.text, variant.entities = parsed.text, parsed.entities
    # Placeholder media item: only the text/caption limit matters here, real media are attached later.
    media: list[dict[str, Any]] = [{"type": "photo", "size": 1}] if with_media else []
    variant.validation = validate_post(parsed.text, parsed.entities, media, is_premium=False)
    return variant


def _usage(response: Any) -> Usage:
    u = response.usage
    return Usage(
        input_tokens=u.input_tokens or 0,
        output_tokens=u.output_tokens or 0,
        cache_read_tokens=getattr(u, "cache_read_input_tokens", None) or 0,
        cache_write_tokens=getattr(u, "cache_creation_input_tokens", None) or 0,
    )


async def ask_json(
    client: anthropic.AsyncAnthropic,
    *,
    system: str,
    user: str,
    schema: dict[str, Any],
    max_tokens: int,
    truncated_hint: str = "try again",
) -> tuple[dict[str, Any], Usage, str]:
    """One request with a cached system prompt and a JSON-schema answer. Errors become AiError codes."""
    settings = get_settings()
    try:
        response = await client.messages.create(
            model=settings.ai_model,
            max_tokens=max_tokens,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user}],
            output_config={"effort": settings.ai_effort, "format": {"type": "json_schema", "schema": schema}},
        )
    except anthropic.AuthenticationError as exc:
        raise AiError("AI_AUTH", "Invalid Anthropic API key") from exc
    except anthropic.RateLimitError as exc:
        raise AiError("AI_RATE_LIMIT", "AI rate limit reached, try again later") from exc
    except anthropic.BadRequestError as exc:
        raise AiError("AI_BAD_REQUEST", exc.message) from exc
    except anthropic.APIStatusError as exc:
        raise AiError("AI_UNAVAILABLE", f"AI service error ({exc.status_code})") from exc
    except anthropic.APIConnectionError as exc:
        raise AiError("AI_UNAVAILABLE", "Cannot reach AI service") from exc

    usage = _usage(response)
    if response.stop_reason == "refusal":
        raise AiError("AI_REFUSED", "AI declined this task")
    if response.stop_reason == "max_tokens":
        raise AiError("AI_TRUNCATED", f"AI answer was cut off, {truncated_hint}")
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise AiError("AI_BAD_OUTPUT", "AI returned an unexpected answer") from exc
    if not isinstance(data, dict):
        raise AiError("AI_BAD_OUTPUT", "AI returned an unexpected answer")
    return data, usage, response.model or settings.ai_model


async def generate_posts(
    task: str,
    *,
    variants: int = 3,
    with_media: bool = False,
    client: anthropic.AsyncAnthropic | None = None,
) -> GenerationResult:
    task = task.strip()
    if not task:
        raise AiError("EMPTY_TASK", "Task is empty")
    if len(task) > MAX_TASK_LENGTH:
        raise AiError("TASK_TOO_LONG", f"Task is longer than {MAX_TASK_LENGTH} characters")
    variants = max(1, min(variants, MAX_VARIANTS))
    settings = get_settings()
    data, usage, model = await ask_json(
        client or make_client(),
        system=SYSTEM_PROMPT,
        user=_user_message(task, variants, length_limit(with_media)),
        schema=_OUTPUT_SCHEMA,
        max_tokens=MAX_OUTPUT_TOKENS,
        truncated_hint="ask for shorter posts",
    )
    raw = data.get("variants")
    if not isinstance(raw, list):
        raise AiError("AI_BAD_OUTPUT", "AI returned an unexpected answer")

    checked = [check_variant(v, with_media) for v in raw if isinstance(v, str) and v.strip()][:variants]
    return GenerationResult(variants=checked, usage=usage, model=model or settings.ai_model)


async def record_usage(db: AsyncSession, user_id: int, kind: str, model: str, usage: Usage) -> AiUsage:
    row = AiUsage(
        user_id=user_id,
        kind=kind,
        model=model,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_tokens=usage.cache_read_tokens,
        cache_write_tokens=usage.cache_write_tokens,
    )
    db.add(row)
    return row


async def tokens_used(db: AsyncSession, user_id: int, since: Any | None = None) -> int:
    """All tokens (input + output + cache) spent by the user, optionally since a datetime."""
    total = (
        func.coalesce(func.sum(AiUsage.input_tokens), 0)
        + func.coalesce(func.sum(AiUsage.output_tokens), 0)
        + func.coalesce(func.sum(AiUsage.cache_read_tokens), 0)
        + func.coalesce(func.sum(AiUsage.cache_write_tokens), 0)
    )
    query = select(total).where(AiUsage.user_id == user_id)
    if since is not None:
        query = query.where(AiUsage.created_at >= since)
    return int(await db.scalar(query) or 0)
