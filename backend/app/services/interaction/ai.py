"""AI side of account interaction (ADR-020): account personas and dialog lines, both written by Claude (AI_MODEL)."""

import random
from dataclasses import dataclass
from typing import Any

import anthropic

from app.services.ai.generator import AiError, Usage, ask_json, make_client

PERSONA_MAX_TOKENS = 4000
LINE_MAX_TOKENS = 4000
MAX_LINE_LENGTH = 400  # characters; longer answers are rejected (the step is retried later)

# Everyday topics for new dialogs between accounts; the AI adapts them to both personas.
TOPICS = (
    "weekend plans", "a film or series recently watched", "food and cooking", "the weather lately",
    "a trip or a place worth visiting", "music", "sports news", "work and how the week is going",
    "pets", "a new phone or gadget", "books", "coffee and favourite cafes", "games", "health and sleep",
    "shopping and good deals", "a funny thing that happened", "plans for the holidays", "learning something new",
)  # fmt: skip

# Random starting traits: without them the AI tends to produce near-identical personas for every account.
_AGES = ("19-23", "24-29", "30-36", "37-45", "46-55", "56-65")
_OCCUPATIONS = (
    "student", "office worker", "nurse", "teacher", "programmer", "driver", "shop assistant", "freelance designer",
    "engineer", "small business owner", "accountant", "cook", "mechanic", "retired", "sales manager", "barber",
)  # fmt: skip
_TEMPERS = ("calm and laconic", "cheerful and talkative", "ironic", "curious, asks a lot", "a bit grumpy but kind",
            "polite and careful", "energetic, jumps between topics", "dreamy")  # fmt: skip
_INTERESTS = (
    "football", "basketball", "running", "gym", "fishing", "hiking", "cycling", "cooking", "baking", "gardening",
    "video games", "board games", "anime", "rock music", "electronic music", "podcasts", "photography", "cars",
    "travel", "history", "science news", "crypto", "fashion", "makeup", "pets", "DIY repairs", "reading novels",
    "series", "stand-up comedy", "coffee", "tea", "yoga", "dancing", "chess", "camping",
)  # fmt: skip

PERSONA_SYSTEM = """You create believable personas for Telegram users who chat with friends in private messages.
A persona describes how a person writes, not a biography: language, tone, typical message length, emoji habits,
interests. Personas must look like ordinary adults; never celebrities, never controversial or sensitive traits.
Write every field in English except `language`, which is an ISO 639-1 code."""

PERSONA_SCHEMA = {
    "type": "object",
    "properties": {
        "language": {"type": "string", "description": "ISO 639-1 code of the language the person writes in"},
        "style": {"type": "string", "description": "tone and manner of writing, 1-2 sentences"},
        "interests": {"type": "array", "items": {"type": "string"}},
        "message_length": {"type": "string", "enum": ["very short", "short", "medium"]},
        "emoji": {"type": "string", "enum": ["never", "rarely", "often"]},
        "quirks": {"type": "string", "description": "small writing habits, e.g. no capital letters, uses 'haha'"},
    },
    "required": ["language", "style", "interests", "message_length", "emoji", "quirks"],
    "additionalProperties": False,
}

DIALOG_SYSTEM = """You write the next message of a casual private Telegram chat between two acquaintances.
You write as one of them (described by the persona) to the other one.

How to write:
- One message only, like a real person typing on a phone: usually one short sentence, sometimes two.
- Follow the persona: its language, tone, message length, emoji habits and quirks. Plain text only, no Markdown.
- React to what the other person said last; ask something back now and then, but not every time.
- Keep to the topic loosely; small natural drift is fine. Do not repeat what was already said.
- Never mention AI, bots, prompts, accounts, Telegram itself, promotions or links. No phone numbers, emails or
  addresses. Do not arrange real meetings, calls, money or purchases. Avoid politics, religion and other
  sensitive subjects; steer away politely if the other person brings them up.
- If the request names a required language, write only in it, even when the persona or the chat so far uses
  another language.
- When the conversation has reached a natural end (usually after 6-14 messages in total), write a short goodbye
  and set end_dialog to true. Otherwise end_dialog is false."""

LINE_SCHEMA = {
    "type": "object",
    "properties": {"message": {"type": "string"}, "end_dialog": {"type": "boolean"}},
    "required": ["message", "end_dialog"],
    "additionalProperties": False,
}


LANGUAGE_NAMES = {
    "uk": "Ukrainian", "en": "English", "es": "Spanish", "ru": "Russian", "pt": "Portuguese", "de": "German",
    "fr": "French", "it": "Italian", "pl": "Polish", "tr": "Turkish", "id": "Indonesian", "ar": "Arabic",
    "fa": "Persian", "hi": "Hindi", "uz": "Uzbek", "kk": "Kazakh", "be": "Belarusian", "ro": "Romanian",
    "nl": "Dutch", "cs": "Czech", "vi": "Vietnamese", "th": "Thai", "ja": "Japanese", "ko": "Korean", "zh": "Chinese",
}  # fmt: skip


@dataclass(slots=True)
class Line:
    text: str
    end_dialog: bool
    usage: Usage
    model: str


@dataclass(slots=True)
class Turn:
    mine: bool  # written by the account that is answering now
    text: str


def pick_topic(rng: random.Random | None = None, exclude: str | None = None) -> str:
    choices = [t for t in TOPICS if t != exclude]
    return (rng or random).choice(choices)


def persona_text(persona: dict[str, Any] | None, name: str | None) -> str:
    p = persona or {}
    lines = [f"Name: {name or 'unknown'}"]
    for key in ("language", "style", "message_length", "emoji", "quirks"):
        if p.get(key):
            lines.append(f"{key.replace('_', ' ').capitalize()}: {p[key]}")
    if p.get("interests"):
        lines.append("Interests: " + ", ".join(str(i) for i in p["interests"]))
    return "\n".join(lines)


def seed_traits(rng: random.Random | None = None) -> str:
    rng = rng or random.Random()
    interests = ", ".join(rng.sample(_INTERESTS, 3))
    return (f"Age: {rng.choice(_AGES)}; occupation: {rng.choice(_OCCUPATIONS)}; temper: {rng.choice(_TEMPERS)}; "
            f"some interests: {interests}")  # fmt: skip


async def generate_persona(
    *,
    name: str | None,
    language: str | None,
    hint: str | None = None,
    client: anthropic.AsyncAnthropic | None = None,
    rng: random.Random | None = None,
) -> tuple[dict[str, Any], Usage, str]:
    """A new persona; `language` (e.g. the account's lang_code) is kept, `hint` is the user's wish.
    Random starting traits make personas of different accounts differ."""
    request = [f"First name: {name or 'unknown'}"]
    request.append(f"Language: {language}" if language else "Language: choose a common one")
    request.append(f"Starting traits (build on them, make the person distinct): {seed_traits(rng)}")
    if hint:
        request.append(f"User's wishes (they override the starting traits): {hint.strip()[:500]}")
    request.append("Create one persona.")
    data, usage, model = await ask_json(
        client or make_client(),
        system=PERSONA_SYSTEM,
        user="\n".join(request),
        schema=PERSONA_SCHEMA,
        max_tokens=PERSONA_MAX_TOKENS,
    )
    if language:
        data["language"] = language
    return data, usage, model


def _dialog_request(
    persona: str, partner: str, topic: str, summary: str | None, history: list[Turn], language: str | None
) -> str:
    parts = [f"You are:\n{persona}", f"You are writing to: {partner}", f"Topic: {topic}"]
    if summary:
        parts.append(f"Earlier you already talked about: {summary}")
    if history:
        transcript = "\n".join(f"{'You' if t.mine else 'Them'}: {t.text}" for t in history)
        parts.append(f"Chat so far (oldest first):\n{transcript}")
        parts.append("Write your next message.")
    else:
        parts.append("The chat is empty. Write the first message that starts a conversation on the topic.")
    if language:  # last, so it wins over the language of the persona and of the chat so far
        name = LANGUAGE_NAMES.get(language, language)
        parts.append(f"Required language: {name} ({language}). Write the message only in {name}, even if the chat "
                     "so far is in another language; keep the persona's style and habits.")  # fmt: skip
    return "\n\n".join(parts)


async def compose_line(
    *,
    persona: dict[str, Any] | None,
    name: str | None,
    partner_name: str | None,
    topic: str,
    summary: str | None,
    history: list[Turn],
    language: str | None = None,
    client: anthropic.AsyncAnthropic | None = None,
) -> Line:
    """`language` set: the dialog is written in it (group setting); None: in the persona's language."""
    if language:
        persona = {k: v for k, v in (persona or {}).items() if k != "language"}
    request = _dialog_request(
        persona_text(persona, name), partner_name or "a friend", topic, summary, history, language
    )
    data, usage, model = await ask_json(
        client or make_client(),
        system=DIALOG_SYSTEM,
        user=request,
        schema=LINE_SCHEMA,
        max_tokens=LINE_MAX_TOKENS,
    )
    text = str(data.get("message") or "").strip()
    if not text:
        raise AiError("AI_EMPTY", "AI returned an empty message")
    if len(text) > MAX_LINE_LENGTH:
        raise AiError("AI_TOO_LONG", "AI message is too long")
    return Line(text=text, end_dialog=bool(data.get("end_dialog")), usage=usage, model=model)
