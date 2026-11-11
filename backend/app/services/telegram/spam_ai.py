"""The AI reads a @SpamBot answer the keyword check did not recognise (ADR-019, 2026-11-11).

SpamBot answers in the account's language, and the keyword lists cover a dozen languages only (and their wording is
partly a guess). An unknown text left the account "active" although Telegram had blocked it. So a text the keywords
miss goes to the AI, which reads it in any language. The keywords stay first: they are instant and free.
The tokens are recorded as `ai_usage.kind = "spam_check"`: a service check, not counted in the user's AI limit.
"""

from datetime import UTC, datetime

import anthropic

from app.models.enums import SpamStatus
from app.services.ai.generator import AiError, Usage, ask_json, make_client
from app.services.telegram.spam import SpamCheck

MAX_TOKENS = 1000
TEXT_MAX = 2000  # SpamBot answers are a few sentences; anything longer is cut

SYSTEM = """You read the reply of Telegram's official @SpamBot to "/start" and say what it means for the account.
The reply can be in any language. Classify it:
- "free": the account has no limits ("good news, no limits are currently applied", "free as a bird").
- "limited": the account is limited / restricted for spam: it cannot message people who do not have its number or
  add them to groups, until a date or with no end date.
- "blocked": the account is blocked, banned or frozen for violations of the Terms of Service.
- "unknown": the text is not a status answer (an error, a menu, a question, something unrelated).
If the reply gives the date and time when a limit ends, return it in "until" as ISO 8601 in UTC
(e.g. "2026-11-25T14:35:00Z"); otherwise return an empty string. Never invent a date."""

SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["free", "limited", "blocked", "unknown"]},
        "until": {"type": "string"},
    },
    "required": ["status", "until"],
    "additionalProperties": False,
}


def _until(raw: str) -> datetime | None:
    if not raw.strip():
        return None
    try:
        value = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def classify_spambot_reply(
    text: str, *, client: anthropic.AsyncAnthropic | None = None
) -> tuple[SpamCheck, Usage, str]:
    """SpamBot's text -> status (and the end of a limit). AiError when the AI is unavailable or answers oddly."""
    data, usage, model = await ask_json(
        client or make_client(),
        system=SYSTEM,
        user=f"The reply of @SpamBot:\n\n{text[:TEXT_MAX]}",
        schema=SCHEMA,
        max_tokens=MAX_TOKENS,
    )
    try:
        status = SpamStatus(str(data.get("status")))
    except ValueError as exc:
        raise AiError("AI_BAD_OUTPUT", "AI returned an unexpected status") from exc
    until = _until(str(data.get("until") or "")) if status == SpamStatus.LIMITED else None
    return SpamCheck(status, until, text), usage, model
