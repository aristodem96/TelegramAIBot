"""AI texts of a global owner task (ADR-036): a different text for every account of a run, written before sending.

Up to 5 texts per request (`generate_posts`), a few requests in parallel; each round tells the AI the openings of the
texts written so far so the run does not repeat itself. Tokens go to the owner's `ai_usage` (kind `owner_task`),
which no plan quota counts."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime

import anthropic
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OwnerTask, OwnerTaskRun
from app.models.enums import OwnerItemStatus, OwnerRunStatus, OwnerTargetKind
from app.services.ai.generator import (
    MAX_VARIANTS,
    AiError,
    GenerationResult,
    generate_posts,
    make_client,
    record_usage,
)
from app.services.owner_tasks import service
from app.services.posting.formatting import Entity

log = logging.getLogger(__name__)

USAGE_KIND = "owner_task"
LENGTHS = {"short": 200, "medium": 500, "long": 1000}
PARALLEL_REQUESTS = 3
MAX_ROUNDS_WITHOUT_PROGRESS = 2
AVOID_SAMPLES = 30

_WHERE = {
    OwnerTargetKind.CHAT: "a message in a Telegram group chat, written the way a member of the chat writes",
    OwnerTargetKind.COMMENTS: "a comment under a Telegram channel post, written the way a reader comments",
    OwnerTargetKind.USER: "a private Telegram message to one person",
}


def _now() -> datetime:
    return datetime.now(UTC)


def brief(task: OwnerTask, avoid: list[str] | None = None) -> str:
    """The generation task built from the owner's fields."""
    lines = [f"Write {_WHERE[task.target_kind]}.", f"What it is about: {(task.ai_task or '').strip()}"]
    if task.ai_tone:
        lines.append(f"Tone: {task.ai_tone}.")
    if task.ai_language:
        lines.append(f"Language: {task.ai_language}.")
    limit = LENGTHS.get(task.ai_length or "medium", LENGTHS["medium"])
    lines.append(f"Length: at most {limit} characters. Plain text with a natural style; no hashtags unless asked.")
    lines.append("Every variant is sent by a different person: vary wording, structure and opening.")
    if avoid:
        sample = "\n".join(f"- {a}" for a in avoid[-AVOID_SAMPLES:])
        lines.append(f"Texts already written by others (do not repeat their openings or wording):\n{sample}")
    return "\n".join(lines)


@dataclass(slots=True)
class _Batch:
    texts: list[tuple[str, list[Entity]]]
    result: GenerationResult | None = None
    error: str = ""


async def _round(task: OwnerTask, need: int, avoid: list[str], client: anthropic.AsyncAnthropic) -> list[_Batch]:
    sizes: list[int] = []
    while need > 0 and len(sizes) < PARALLEL_REQUESTS:
        sizes.append(min(MAX_VARIANTS, need))
        need -= sizes[-1]
    prompt = brief(task, avoid)
    results = await asyncio.gather(
        *(generate_posts(prompt, variants=n, client=client) for n in sizes), return_exceptions=True
    )
    batches = []
    for result in results:
        if isinstance(result, AiError):
            log.warning("Owner task %s: AI request failed: %s", task.id, result)
            batches.append(_Batch([], error=result.code))
        elif isinstance(result, BaseException):
            raise result
        else:
            batches.append(_Batch([(v.text, v.entities) for v in result.variants if v.ok], result))
    return batches


async def prepare_run(db: AsyncSession, run_id: int, client: anthropic.AsyncAnthropic | None = None) -> str:
    """Write the texts of a preparing run, then start sending. Safe to call again (fills only what is missing)."""
    run = await db.get(OwnerTaskRun, run_id)
    if run is None or run.status != OwnerRunStatus.PREPARING:
        return "noop"
    task = await db.get(OwnerTask, run.task_id)
    assert task is not None
    items = [i for i in await service.items_of_run(db, run.id, (OwnerItemStatus.WAITING,)) if not i.text]
    avoid: list[str] = []
    error = ""
    stalls = 0
    try:
        client = client or make_client()
    except AiError as exc:
        error, stalls = exc.code, MAX_ROUNDS_WITHOUT_PROGRESS  # no AI key: nothing to try
    while items and stalls < MAX_ROUNDS_WITHOUT_PROGRESS:
        got = 0
        for batch in await _round(task, len(items), avoid, client):  # type: ignore[arg-type]
            if batch.result is not None and task.created_by is not None:
                await record_usage(db, task.created_by, USAGE_KIND, batch.result.model, batch.result.usage)
            error = batch.error or error
            for text, entities in batch.texts:
                if not items:
                    break
                item = items.pop(0)
                item.text, item.entities = text, entities
                avoid.append(text.split("\n", 1)[0][:80])
                got += 1
        await db.commit()
        stalls = 0 if got else stalls + 1
    for item in items:  # no text after all tries
        item.status, item.error_code = OwnerItemStatus.FAILED, error or "AI_NO_TEXT"
        item.error_text = "The AI did not write a valid text"
    run = await db.get(OwnerTaskRun, run_id)
    assert run is not None
    if run.status != OwnerRunStatus.PREPARING:  # stopped meanwhile
        await db.commit()
        return "stopped"
    if items:
        run.error = f"{len(items)} text(s) not written: {error or 'AI_NO_TEXT'}"
    await service.start_sending(db, run, _now())
    await db.commit()
    return f"ready, failed {len(items)}"
