"""Premium (custom) emoji a user can give to the AI (ADR-014): collected from the user's own posts — imported from
Saved Messages or made in the editor — because a custom emoji is a document id the model cannot know or invent."""

from collections import Counter

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon.helpers import add_surrogate, del_surrogate

from app.models import Post
from app.services.posting.formatting import Entity

MAX_EMOJI = 40  # most used ones go to the prompt
POSTS_SCANNED = 300


def custom_emoji_of(text: str, entities: list[Entity]) -> dict[int, str]:
    """document_id -> the character shown in place of the emoji (also its plain fallback)."""
    utf16 = add_surrogate(text)
    found: dict[int, str] = {}
    for e in entities:
        if e["type"] == "custom_emoji":
            char = del_surrogate(utf16[e["offset"] : e["offset"] + e["length"]])
            if char.strip():
                found[int(e["document_id"])] = char
    return found


async def user_premium_emoji(db: AsyncSession, user_id: int) -> dict[int, str]:
    """The user's Premium emoji, most used first."""
    posts = await db.scalars(
        select(Post)
        .where(Post.user_id == user_id, Post.has_premium_content.is_(True))
        .order_by(Post.id.desc())
        .limit(POSTS_SCANNED)
    )
    chars: dict[int, str] = {}
    uses: Counter[int] = Counter()
    for post in posts:
        for doc_id, char in custom_emoji_of(post.text, post.entities).items():
            chars.setdefault(doc_id, char)
            uses[doc_id] += 1
    return {doc_id: chars[doc_id] for doc_id, _ in uses.most_common(MAX_EMOJI)}


def emoji_context(emoji: dict[int, str]) -> str | None:
    if not emoji:
        return None
    tags = "\n".join(f'<tg-emoji emoji-id="{doc_id}">{char}</tg-emoji>' for doc_id, char in emoji.items())
    return (
        "The user's Premium emoji. Prefer them over regular emoji: wherever an emoji fits the text, use one of these "
        "tags, copied exactly (the same emoji-id and the same character inside). Use regular emoji only when none "
        f"of these fits the meaning:\n{tags}"
    )
