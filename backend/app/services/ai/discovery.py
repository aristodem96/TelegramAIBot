"""The AI parts of the topic group search (ADR-042): search queries for a topic, how well a group fits the topic, and a
short folder name. Tokens are recorded as `ai_usage.kind = "discovery"`: a service step, not counted in the user's AI
limit."""

from typing import Any

import anthropic

from app.core.tg_limits import FOLDER_TITLE_MAX as FOLDER_NAME_MAX
from app.services.ai.generator import AiError, Usage, ask_json, make_client

KIND = "discovery"
MAX_QUERIES = 30  # broad
MAX_PRECISE_QUERIES = 20
MAX_MORE_QUERIES = 20

QUERIES_SYSTEM = """You help find public Telegram group chats about a topic. The Telegram search matches the words in a
group's title and username and returns only about ten results per query, so ONE query finds very little: the search
needs MANY DIFFERENT short queries. Different WORDS find different groups; rearranging the same words finds the
same ones.
Return queries of 1-2 words (never a long phrase) that are different from each other:
- the core word in its forms: singular and plural, with and without a prefix, slang and the short spelling;
- places and audiences: city, its abbreviations and nicknames (for example мск, спб, питер), districts, nearby words
  people put in titles ("девушки москвы", "парни москвы");
- synonyms and neighbouring subjects people discuss together with the topic, and narrower sub-topics;
- the same words in English and in Latin letters as they appear in usernames (znakomstva, msk, moscow);
- a few of the queries with a chat word (чат, chat, общение, group) next to the topic word: such queries find
  chats and not channels; the rest without it.
No hashtags, no quotes, no duplicates, no queries that only reorder the words of another one.
"language": the language of the topic as an ISO 639-1 code (uk, ru, en ...)."""

MORE_SYSTEM = """You help find more public Telegram group chats about a topic. Telegram search matches the words in
group titles and usernames and returns about ten results per query. You get the topic, the titles of groups that fit it
well and the queries already tried. Return NEW short queries (1-2 words) that would find OTHER groups like these:
- distinctive words from the titles and usernames (names of places, audiences, slang, abbreviations),
- synonyms, neighbouring subjects, other cities or districts, English and Latin-letter spellings.
Every query must still be about the topic: never a generic word alone (тест, отчеты, агентство, работа) and never a
word that names only the audience or the subject of one example group (риелторы for "рассылка для риелторов").
Do not repeat or merely reorder the queries already tried. No hashtags, no quotes, no duplicates."""

MORE_SCHEMA = {
    "type": "object",
    "properties": {"queries": {"type": "array", "items": {"type": "string"}}},
    "required": ["queries"],
    "additionalProperties": False,
}

PRECISE_QUERIES_SYSTEM = """You help find public Telegram group chats that are exactly about a topic, by searching their
titles and usernames. The search returns about ten results per query. Return a SMALL set of short queries (1-3 words)
that stay close to the topic:
- always keep what makes the topic specific (a city, an audience, a niche): never drop it to get more results;
- the topic's own words and their direct synonyms and common spellings (including the short form of a place name);
- the slang, jargon and short forms people of this niche put in chat titles (for example тг / tg / телега for
  Telegram, инвайт for adding members, крипта for cryptocurrency), in the topic's language and in Latin letters;
  not a word that mostly names something else (a bare "спам" finds junk chats made for spamming, not the niche);
- most queries with a chat word (чат, chat, общение, group) next to the topic word, so the results are chats and not
  channels; a few without it.
No hashtags, no quotes, no duplicates, no unrelated words.
"language": the language of the topic as an ISO 639-1 code (uk, ru, en ...)."""

CHANNELS_NOTE = """
These queries look for CHANNELS, not chats: never add a chat word (чат, chat, общение, group, группа) to a query —
plain topic words are what finds channels."""

CHANNEL_RELEVANCE_SYSTEM = """You judge how well Telegram channels fit a topic. For every channel you get a number, the
title, the username and, when known, its last posts (cut short). Score 0-100:
- 80-100: clearly a channel about the topic.
- 50-79: partly about the topic, or a broad channel where the topic is a regular subject.
- 20-49: only loosely related.
- 0-19: unrelated, or a pure advertising / spam feed where the topic is only a pretext.
When the topic itself is about advertising, promotion, mailing, traffic or PR, channels about such services DO fit.
Judge by what is written, in any language. Return a score for every number given."""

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
When the topic itself is about advertising, promotion, mailing, spam, traffic, PR or selling such services (for example
"рассылка", "реклама", "пиар", "трафик", "продвижение"), a board where people offer and look for these services IS
about the topic: score it by the topic like any other chat, do not push it down for being full of ads.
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
    topic: str,
    *,
    mode: str = "broad",
    kind: str = "chats",
    limit: int | None = None,
    client: anthropic.AsyncAnthropic | None = None,
) -> tuple[list[str], str, Usage, str]:
    """Topic -> (search queries, language of the topic, usage, model). `mode` "precise": a few queries close to the
    topic's own words; "broad": many different ones. `kind` "channels": queries that find channels (ADR-062).
    AiError when the AI is unavailable."""
    precise = mode == "precise"
    limit = limit or (MAX_PRECISE_QUERIES if precise else MAX_QUERIES)
    system = PRECISE_QUERIES_SYSTEM if precise else QUERIES_SYSTEM
    data, usage, model = await ask_json(
        client or make_client(),
        system=system + (CHANNELS_NOTE if kind == "channels" else ""),
        user=f"Topic: {topic.strip()}\nGive up to {limit} queries.",
        schema=QUERIES_SCHEMA,
        max_tokens=2500,  # 24 short queries are ~300 tokens; the rest is room for a model that spreads the JSON out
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


async def more_queries(
    topic: str,
    titles: list[str],
    used: list[str],
    *,
    limit: int = MAX_MORE_QUERIES,
    client: anthropic.AsyncAnthropic | None = None,
) -> tuple[list[str], Usage, str]:
    """New search queries from the titles of the groups that fit the topic well (the second wave of a search).
    Queries already tried are dropped. AiError when the AI is unavailable."""
    sample = "\n".join(f"- {t[:70]}" for t in titles[:12])
    data, usage, model = await ask_json(
        client or make_client(),
        system=MORE_SYSTEM,
        user=(
            f"Topic: {topic.strip()}\n\nGroups that fit well:\n{sample}\n\n"
            f"Queries already tried: {', '.join(used[:60])}\n\nGive up to {limit} new queries."
        ),
        schema=MORE_SCHEMA,
        max_tokens=2500,
    )
    seen = {u.lower() for u in used}
    queries: list[str] = []
    for raw in data.get("queries") or []:
        query = _clean_query(str(raw))
        if len(query) >= 2 and query.lower() not in seen:
            seen.add(query.lower())
            queries.append(query)
    return queries[:limit], usage, model


async def score_relevance(
    topic: str, groups: list[dict[str, Any]], *, kind: str = "chats", client: anthropic.AsyncAnthropic | None = None
) -> tuple[dict[int, int], Usage, str]:
    """`groups`: [{id, title, username, snippets?: [str]}] -> ({id: 0-100}, usage, model). Missing ids score 0.
    `kind` "channels": the items are channels and the snippets their posts (ADR-062)."""
    channels = kind == "channels"
    lines = []
    for g in groups:
        line = f"{g['id']}. {g['title']} (@{g['username']})"
        snippets = [str(s).replace("\n", " ")[:110] for s in (g.get("snippets") or [])[:6] if s]
        if snippets:
            line += ("\n   last posts: " if channels else "\n   last messages: ") + " | ".join(snippets)
        lines.append(line)
    data, usage, model = await ask_json(
        client or make_client(),
        system=CHANNEL_RELEVANCE_SYSTEM if channels else RELEVANCE_SYSTEM,
        user=f"Topic: {topic.strip()}\n\n{'Channels' if channels else 'Groups'}:\n" + "\n".join(lines),
        schema=RELEVANCE_SCHEMA,
        max_tokens=min(4000, 300 + 40 * len(groups)),  # a score is ~15 tokens; the model may spread the JSON out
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
