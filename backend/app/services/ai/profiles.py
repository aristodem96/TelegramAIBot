"""AI filling of a bulk profile change: the user describes the brand / role of the accounts, Claude writes a distinct
name and bio for every account within Telegram limits (docs/modules/accounts.md)."""

import anthropic
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import tg_limits
from app.models import ProfileBatch, TgAccount
from app.models.enums import ProfileBatchStatus
from app.services.ai.generator import AiError, Usage, ask_json, make_client, record_usage

MAX_PROFILES = 100
MAX_TOKENS = 16000

PROFILES_SYSTEM = """You write Telegram profiles (first name, last name, bio) for several accounts of one user.
The user describes who the accounts are: a brand, a role (e.g. shop managers, support, community members), tone and
language. Every account gets its own profile.

Rules:
- Profiles must look like real people or real roles of the brand, all different from each other (names, wording).
- first_name: 1-64 characters; last_name: 0-64 characters (may be empty if the role does not need it).
- bio: plain text, no links, no phone numbers, no hashtags, within the length limit given in the request.
- username (only when asked): 5-32 characters, Latin letters, digits and underscore, starting with a letter, unique and
  plausible (not just the brand with a number).
- Write in the language of the description unless another language is requested."""


def _schema(with_username: bool) -> dict:  # type: ignore[type-arg]
    props = {
        "first_name": {"type": "string"},
        "last_name": {"type": "string"},
        "bio": {"type": "string"},
    }
    if with_username:
        props["username"] = {"type": "string"}
    profile = {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
    return {
        "type": "object",
        "properties": {"profiles": {"type": "array", "items": profile}},
        "required": ["profiles"],
        "additionalProperties": False,
    }


def _fit(text: str, limit: int) -> str:
    """If the AI went over the limit: cut after the last full sentence that fits, otherwise at a word boundary."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    head = text[:limit]
    end = max(head.rfind(p) for p in ".!?")
    if end >= limit // 2:
        return head[: end + 1]
    cut = head.rsplit(" ", 1)[0]
    return cut.rstrip(" ,.;:-") or head


async def generate_profiles(
    count: int,
    description: str,
    *,
    bio_limit: int,
    language: str | None = None,
    with_username: bool = False,
    client: anthropic.AsyncAnthropic | None = None,
) -> tuple[list[dict[str, str]], Usage, str]:
    description = description.strip()
    if not description:
        raise AiError("EMPTY_TASK", "Describe who the accounts are")
    if not 1 <= count <= MAX_PROFILES:
        raise AiError("BAD_COUNT", f"1-{MAX_PROFILES} profiles at a time")
    target = max(20, bio_limit * 2 // 3)
    request = [
        f"Description:\n{description[:3000]}",
        f"Number of profiles: {count}",
        f"Bio length limit: {bio_limit} characters, a hard limit; aim for {target - 15}-{target} characters "
        "and finish the sentence.",
    ]
    if language:
        request.append(f"Language: {language}")
    if with_username:
        request.append("Also suggest a username for every profile.")
    data, usage, model = await ask_json(
        client or make_client(),
        system=PROFILES_SYSTEM,
        user="\n\n".join(request),
        schema=_schema(with_username),
        max_tokens=MAX_TOKENS,
    )
    profiles = [p for p in data.get("profiles") or [] if isinstance(p, dict) and str(p.get("first_name", "")).strip()]
    if len(profiles) < count:
        raise AiError("AI_BAD_OUTPUT", f"AI returned {len(profiles)} profiles instead of {count}")
    return profiles[:count], usage, model


async def ai_fill(
    db: AsyncSession,
    batch: ProfileBatch,
    description: str,
    *,
    language: str | None = None,
    with_username: bool = False,
    client: anthropic.AsyncAnthropic | None = None,
) -> None:
    """Fill names and bios (and usernames, if asked) of a draft batch; the user can still edit them. Caller commits."""
    if batch.status != ProfileBatchStatus.DRAFT:
        raise AiError("NOT_DRAFT", "Only a draft can be filled")
    accounts = {
        a.id: a
        for a in await db.scalars(select(TgAccount).where(TgAccount.id.in_([i.account_id for i in batch.items])))
    }
    # One limit for the whole request: the shortest bio among the accounts (Premium accounts allow longer ones).
    bio_limit = min(tg_limits.bio_limit(a.is_premium) for a in accounts.values())
    profiles, usage, model = await generate_profiles(
        len(batch.items), description, bio_limit=bio_limit, language=language, with_username=with_username,
        client=client,
    )  # fmt: skip
    await record_usage(db, batch.user_id, "profile", model, usage)
    for item, profile in zip(batch.items, profiles, strict=True):
        item.first_name = _fit(str(profile["first_name"]), tg_limits.FIRST_NAME_MAX)
        item.last_name = _fit(str(profile.get("last_name", "")), tg_limits.LAST_NAME_MAX)
        item.bio = _fit(str(profile.get("bio", "")), bio_limit)
        if with_username and profile.get("username"):
            item.username = str(profile["username"]).strip().lstrip("@")[: tg_limits.USERNAME_MAX]
