"""The AI writes an auto-reply from the template's instruction and the person's messages (ADR-038)."""

import anthropic

from app.services.ai.generator import AiError, Usage, ask_json, make_client

REPLY_MAX_TOKENS = 2000
MAX_REPLY_LENGTH = 700  # characters; a longer answer is refused (the person is tried again on the next check)

SYSTEM = """You answer, as an ordinary Telegram user, a person who wrote to them in private messages.
The owner of the account tells you what to answer and where to lead the person; follow it.
How to write:
- One short message like a real person on a phone: 1-3 sentences, plain text, no Markdown, no greetings by template.
- Write in the language of the person's message.
- Answer what the person asked when the description below allows it; never invent prices, terms, links or facts that
  are not in the owner's instruction or description.
- Never say you are an AI, a bot or an auto-reply.
- If the message is rude, spam or off topic, answer briefly and politely along the owner's instruction."""

SCHEMA = {
    "type": "object",
    "properties": {"message": {"type": "string"}},
    "required": ["message"],
    "additionalProperties": False,
}


async def compose_reply(
    *,
    instruction: str,
    about: str | None,
    name: str | None,
    incoming: list[str],
    client: anthropic.AsyncAnthropic | None = None,
) -> tuple[str, Usage, str]:
    """One reply to the person's last messages (oldest first). The owner's texts go to a cached system block."""
    context = f"Owner's instruction:\n{instruction}"
    if about:
        context += f"\n\nWhat the owner offers (rely on it):\n{about}"
    chat = "\n".join(f"- {text[:500]}" for text in incoming[-5:]) or "- (a message without text: a sticker or media)"
    user = f"The person ({name or 'unknown'}) wrote:\n{chat}\n\nWrite the reply."
    data, usage, model = await ask_json(
        client or make_client(), system=SYSTEM, user=user, schema=SCHEMA, max_tokens=REPLY_MAX_TOKENS, context=context
    )
    message = str(data.get("message") or "").strip()
    if not message:
        raise AiError("EMPTY_REPLY", "The AI returned an empty reply")
    if len(message) > MAX_REPLY_LENGTH:
        raise AiError("REPLY_TOO_LONG", "The AI reply is too long")
    return message, usage, model
