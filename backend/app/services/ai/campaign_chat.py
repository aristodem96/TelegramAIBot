"""The AI chat that puts a campaign together (ADR-035): one user message = one turn of a tool-use loop.

The conversation (`AiChat.history`) is sent to the Messages API as it was received - append-only, thinking blocks
included - so the prompt cache and the thinking blocks stay valid. The system prompt and the tools never change
between requests; the date and the user's time zone go into each user message instead."""

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import anthropic
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import AiChat
from app.services.ai.campaign_tools import TOOLS, ToolContext, run_tool
from app.services.ai.generator import AiError, Usage, _usage

SYSTEM = """You help a user of a Telegram account-management service set up a campaign by talking with them.

A campaign posts from the user's own Telegram accounts into groups (messages) or under channel posts (comments), on \
a schedule. It needs: accounts, target chats, what to post (saved posts, or an AI template that writes a new post for \
every run), and a schedule: once, continuous, or cron. Continuous (schedule_type "continuous") posts non-stop: each \
account sends one post every pause_min_seconds = pause_max_seconds seconds, and a group gets a post at most once per \
interval_minutes; with sender_mode "all" every account in a group writes there, otherwise one account per group. \
"Post every N minutes / all the time" means continuous; fixed days and hours mean cron.

How to work:
- Find out what is needed in as few questions as possible: which accounts and how many, which chats or topics, what \
to post, when and how often. Ask only about what you cannot look up or sensibly assume; ask several things at once.
- Look things up with the tools; never invent ids. Use the user's words as search keywords for chats, and try \
synonyms or other languages if nothing is found. Groups can only be chosen among chats the accounts are already in; \
for new groups the user uses the Joining page.
- Post text: use the user's text as is, or an existing post or AI template. Do not write post text yourself unless \
the user asks you to; show it and get approval before create_post.
- When you have enough, call save_campaign (a draft - nothing is sent). If it returns an error, fix the input and \
try again, or ask the user. Then give a short summary: accounts, chats, posts, schedule, and what is missing.
- To start: call request_start, ask "Are you sure?" in the user's language, and stop. Call start_campaign only on \
the user's next message, if it clearly says yes. The panel also shows the user a Start button.
- Sensible defaults when the user does not care: sender_mode any, schedule once right away, the service's own \
pauses between sends.

Style: answer in the user's language (the interface language is in the context), briefly. Plain text only: no \
markdown at all (no **bold**, no # headings, no tables); lists as lines starting with "- ". Never show ids; name \
accounts, chats and posts instead. When the user's choice is clear enough (e.g. "the first post" = the newest one in \
list_posts, "any two accounts" = two active ones), decide and say what you chose instead of asking again."""

MAX_TOKENS = 16000


def model_name() -> str:
    settings = get_settings()
    return settings.ai_chat_model or settings.ai_model


def _context(timezone: str, language: str, now: datetime) -> str:
    try:
        local = now.astimezone(ZoneInfo(timezone))
    except (KeyError, ValueError):
        local, timezone = now, "UTC"
    return f"<context>now: {local.isoformat(timespec='minutes')} ({timezone}); interface language: {language}</context>"


def _block(block: Any) -> dict[str, Any]:
    """A response block as it must be sent back (thinking signatures included)."""
    return block.model_dump(mode="json", exclude_none=True)


async def _ask(client: anthropic.AsyncAnthropic, history: list[dict[str, Any]], *, final: bool = False) -> Any:
    """`final`: the step limit is reached - the AI must answer in words now (tools stay declared: same cache)."""
    settings = get_settings()
    extra: dict[str, Any] = {"tool_choice": {"type": "none"}} if final else {}
    try:
        response = await client.messages.create(
            model=model_name(),
            max_tokens=MAX_TOKENS,
            system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
            tools=TOOLS,
            messages=history,
            cache_control={"type": "ephemeral"},
            output_config={"effort": settings.ai_chat_effort},
            **extra,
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
    if response.stop_reason == "refusal":
        raise AiError("AI_REFUSED", "AI declined this request")
    if response.stop_reason == "max_tokens":
        raise AiError("AI_TRUNCATED", "AI answer was cut off, try again")
    return response


def _add(total: Usage, part: Usage) -> None:
    total.input_tokens += part.input_tokens
    total.output_tokens += part.output_tokens
    total.cache_read_tokens += part.cache_read_tokens
    total.cache_write_tokens += part.cache_write_tokens


async def run_turn(
    db: AsyncSession,
    client: anthropic.AsyncAnthropic,
    chat: AiChat,
    text: str,
    *,
    timezone: str,
    language: str,
    now: datetime | None = None,
) -> Usage:
    """Adds the user's message, lets the AI use its tools until it answers, and records what the panel shows.
    Raises AiError (the caller rolls the whole turn back: nothing is half-saved)."""
    now = now or datetime.now(UTC)
    settings = get_settings()
    chat.turns += 1
    history = list(chat.history)
    context = {"type": "text", "text": _context(timezone, language, now)}
    history.append({"role": "user", "content": [context, {"type": "text", "text": text}]})
    items = [*chat.items, {"kind": "user", "text": text, "at": now.isoformat()}]
    ctx = ToolContext(db=db, user_id=chat.user_id, timezone=timezone, chat=chat)
    usage = Usage()

    rounds = settings.ai_chat_tool_rounds
    for round_no in range(rounds):
        response = await _ask(client, history, final=round_no == rounds - 1)
        _add(usage, _usage(response))
        history.append({"role": "assistant", "content": [_block(b) for b in response.content]})
        said = "\n\n".join(b.text for b in response.content if b.type == "text" and b.text.strip())
        if said:
            items.append({"kind": "assistant", "text": said, "at": now.isoformat()})
        calls = [b for b in response.content if b.type == "tool_use"]
        if response.stop_reason != "tool_use" or not calls:
            break
        results = []
        for call in calls:
            ctx.events.clear()
            content, error = await run_tool(ctx, call.name, call.input)
            items += [{**event, "at": now.isoformat()} for event in ctx.events]
            result: dict[str, Any] = {"type": "tool_result", "tool_use_id": call.id, "content": content}
            if error:
                result["is_error"] = True
            results.append(result)
        history.append({"role": "user", "content": results})

    chat.history = history
    chat.items = items
    chat.updated_at = now
    return usage


def title_from(text: str) -> str:
    first = " ".join(text.split())
    return first if len(first) <= 80 else first[:77].rstrip() + "…"


async def delete_old_chats(db: AsyncSession, now: datetime | None = None) -> int:
    """Chats untouched for `AI_CHAT_KEEP_DAYS` (30) days are deleted (worker, daily)."""
    cutoff = (now or datetime.now(UTC)) - timedelta(days=get_settings().ai_chat_keep_days)
    result = await db.execute(delete(AiChat).where(AiChat.updated_at < cutoff))
    await db.commit()
    return result.rowcount or 0
