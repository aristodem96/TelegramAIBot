"""The AI parts of the topic group search (ADR-042): search queries for a topic, how well a group fits the topic, and a
short folder name. Tokens are recorded as `ai_usage.kind = "discovery"`: a service step, not counted in the user's AI
limit."""

from typing import Any

import anthropic

from app.core.tg_limits import FOLDER_TITLE_MAX as FOLDER_NAME_MAX
from app.services.ai.generator import AiError, Usage, ask_json, make_client

KIND = "discovery"
MAX_QUERIES = 24

QUERIES_SYSTEM = """You help find public Telegram group chats about a topic by searching their titles and usernames.
Return short search queries (1-3 words each) that real group chats on the topic would have in their title.
Rules:
- Write queries in the language of the topic, and also in English and Russian when those languages are used for
  the topic; keep the total up to the limit asked.
- Most queries must contain a chat word (chat, чат, group, community, общение, спілкування, форум) next to the topic
  word: such queries find groups, not channels.
- Cover synonyms and narrow sub-topics, not only the main word. No hashtags, no quotes, no duplicates.
- "language": the language of the topic as an ISO 639-1 code (uk, ru, en ...)."""

QUERIES_SCHEMA = {
    "type": "object",
    "properties": {
        "language": {"type": "string"},
        "queries": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["language", "queries"],
    "additionalProperties": False,
}

RELEVANCE_SYSTEM = """You judge how well Telegram group chats fit a topic. For every group you get a number, the title,
the username and, when known, the last messages (cut short). Score 0-100:
- 80-100: clearly a chat about the topic, people discuss it.
- 50-79: partly about the topic or a broad chat where the topic is a regular subject.
- 20-49: only loosely related.
- 0-19: unrelated, or an advertising / spam / exchange board where the topic is only a pretext.
Judge by what is written, in any language. Return a score for every number given."""

RELEVANCE_SCHEMA = {
    "type": "object",
    "properties": {
        "scores": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "integer"}, "score": {"type": "integer"}},
                "required": ["id", "score"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["scores"],
    "additionalProperties": False,
}

FOLDER_SYSTEM = f"""You name a Telegram folder that holds group chats about one topic.
Return a short name of at most {FOLDER_NAME_MAX} characters (letters, digits and spaces; one emoji at the start is
allowed and counts as characters). Use the language asked. The name says what the groups are about, for example
"Крипта", "SEO", "Fitness". No quotes, no trailing punctuation."""

FOLDER_SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
    "additionalProperties": False,
}


def _clean_query(raw: str) -> str:
    return " ".join(raw.replace("#", " ").replace('"', " ").split())[:60]


async def expand_queries(
    topic: str, *, limit: int = MAX_QUERIES, client: anthropic.AsyncAnthropic | None = None
) -> tuple[list[str], str, Usage, str]:
    """Topic -> (search queries, language of the topic, usage, model). AiError when the AI is unavailable."""
    data, usage, model = await ask_json(
        client or make_client(),
        system=QUERIES_SYSTEM,
        user=f"Topic: {topic.strip()}\nGive up to {limit} queries.",
        schema=QUERIES_SCHEMA,
        max_tokens=1200,
    )
    seen: set[str] = set()
    queries: list[str] = []
    for raw in data.get("queries") or []:
        query = _clean_query(str(raw))
        if len(query) >= 2 and query.lower() not in seen:
            seen.add(query.lower())
            queries.append(query)
    if not queries:
        raise AiError("AI_BAD_OUTPUT", "AI returned no search queries")
    language = str(data.get("language") or "").strip().lower()[:8] or "en"
    return queries[:limit], language, usage, model


async def score_relevance(
    topic: str, groups: list[dict[str, Any]], *, client: anthropic.AsyncAnthropic | None = None
) -> tuple[dict[int, int], Usage, str]:
    """`groups`: [{id, title, username, snippets?: [str]}] -> ({id: 0-100}, usage, model). Missing ids score 0."""
    lines = []
    for g in groups:
        line = f"{g['id']}. {g['title']} (@{g['username']})"
        snippets = [str(s).replace("\n", " ")[:110] for s in (g.get("snippets") or [])[:6] if s]
        if snippets:
            line += "\n   last messages: " + " | ".join(snippets)
        lines.append(line)
    data, usage, model = await ask_json(
        client or make_client(),
        system=RELEVANCE_SYSTEM,
        user=f"Topic: {topic.strip()}\n\nGroups:\n" + "\n".join(lines),
        schema=RELEVANCE_SCHEMA,
        max_tokens=min(4000, 40 + 14 * len(groups)),
    )
    scores: dict[int, int] = {}
    for item in data.get("scores") or []:
        try:
            scores[int(item["id"])] = max(0, min(100, int(item["score"])))
        except (KeyError, TypeError, ValueError):
            continue
    return scores, usage, model


def clip_folder_name(name: str, limit: int = FOLDER_NAME_MAX) -> str:
    return " ".join(name.replace('"', " ").split())[:limit].rstrip(" .,;:-")


async def folder_name(
    topic: str, titles: list[str], language: str | None, *, client: anthropic.AsyncAnthropic | None = None
) -> tuple[str, Usage, str]:
    """A folder name (up to 12 characters) in the language of the topic, from the topic and the group titles."""
    sample = "\n".join(f"- {t[:60]}" for t in titles[:15])
    data, usage, model = await ask_json(
        client or make_client(),
        system=FOLDER_SYSTEM,
        user=f"Topic: {topic.strip()}\nLanguage: {language or 'same as the topic'}\nGroups in the folder:\n{sample}",
        schema=FOLDER_SCHEMA,
        max_tokens=100,
    )
    name = clip_folder_name(str(data.get("name") or ""))
    if not name:
        raise AiError("AI_BAD_OUTPUT", "AI returned an empty folder name")
    return name, usage, model


def numbered_name(base: str, number: int, limit: int = FOLDER_NAME_MAX) -> str:
    """ "Name", "Name 2", "Name 3" ... within the limit: the base is cut to leave room for the number."""
    if number <= 1:
        return clip_folder_name(base, limit)
    suffix = f" {number}"
    return clip_folder_name(base, limit - len(suffix)) + suffix
