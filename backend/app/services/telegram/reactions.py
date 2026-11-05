"""Reactions for idle-time activity (ADR-018): which reactions a chat allows, which one an account puts, limits.

Cached chat reactions (Chat.available_reactions) are plain JSON:
    {"type": "all", "custom": bool}                                  every emoji (+ custom emoji when allowed)
    {"type": "some", "emoji": ["👍", ...], "custom": [doc_id, ...]}  only the listed ones
    {"type": "none"}                                                 reactions are disabled
"""

import random
from datetime import UTC, datetime, timedelta
from typing import Any

from redis.asyncio import Redis
from telethon.tl.types import (
    ChatReactionsAll,
    ChatReactionsNone,
    ChatReactionsSome,
    Message,
    ReactionCustomEmoji,
    ReactionEmoji,
    TypeChatReactions,
    TypeReaction,
)

from app.core.config import get_settings

REACTIONS_NONE: dict[str, Any] = {"type": "none"}

# Everyday reactions with base weights; every account gets its own stable taste on top of them.
BASE_EMOJI: dict[str, float] = {"👍": 30, "❤": 25, "🔥": 20, "😁": 8, "🎉": 7, "👏": 6, "🤩": 4}
# Chance to repeat a reaction other people already put on the message (as people usually do).
JOIN_EXISTING_CHANCE = 0.6


def parse_available(value: TypeChatReactions | None) -> dict[str, Any]:
    """ChatFull.available_reactions -> cache JSON.
    Absent value is taken as the Telegram default (all emoji). VERIFY on live accounts."""
    if value is None:
        return {"type": "all", "custom": False}
    if isinstance(value, ChatReactionsNone):
        return dict(REACTIONS_NONE)
    if isinstance(value, ChatReactionsAll):
        return {"type": "all", "custom": bool(value.allow_custom)}
    if isinstance(value, ChatReactionsSome):
        return {
            "type": "some",
            "emoji": [r.emoticon for r in value.reactions if isinstance(r, ReactionEmoji)],
            "custom": [r.document_id for r in value.reactions if isinstance(r, ReactionCustomEmoji)],
        }
    return dict(REACTIONS_NONE)


def account_taste(account_id: int) -> dict[str, float]:
    """Stable per-account weights, so different accounts do not all put the same reaction."""
    rnd = random.Random(account_id)
    return {emoji: weight * rnd.uniform(0.3, 1.7) for emoji, weight in BASE_EMOJI.items()}


def _allowed(reaction: TypeReaction, available: dict[str, Any], is_premium: bool) -> bool:
    kind = available.get("type")
    if isinstance(reaction, ReactionEmoji):
        return kind == "all" or (kind == "some" and reaction.emoticon in available.get("emoji", []))
    if isinstance(reaction, ReactionCustomEmoji):
        if not is_premium:
            return False
        return (kind == "all" and bool(available.get("custom"))) or (
            kind == "some" and reaction.document_id in available.get("custom", [])
        )
    return False  # paid reactions (stars) and anything new


def already_reacted(message: Message) -> bool:
    results = message.reactions.results if message.reactions else []
    return any(r.chosen_order is not None for r in results)


def can_react_to(message: Message, now: datetime) -> bool:
    """Not own messages, not twice, not too old."""
    max_age = timedelta(days=get_settings().activity_reaction_max_age_days)
    return (
        not message.out and not already_reacted(message) and message.date is not None and now - message.date <= max_age
    )


def choose_reaction(
    rng: random.Random, account_id: int, is_premium: bool, available: dict[str, Any], message: Message
) -> TypeReaction | None:
    """Pick a reaction allowed in the chat: often one already on the message, otherwise by the account's taste."""
    if available.get("type") not in ("all", "some"):
        return None
    existing = [
        (r.reaction, r.count)
        for r in (message.reactions.results if message.reactions else [])
        if _allowed(r.reaction, available, is_premium)
    ]
    if existing and rng.random() < JOIN_EXISTING_CHANCE:
        reactions, weights = zip(*existing, strict=True)
        return rng.choices(reactions, weights=weights)[0]

    candidates: list[TypeReaction] = []
    weights_: list[float] = []
    for emoji, weight in account_taste(account_id).items():
        if _allowed(ReactionEmoji(emoji), available, is_premium):
            candidates.append(ReactionEmoji(emoji))
            weights_.append(weight)
    if available["type"] == "some":
        if not candidates:  # the chat allows only reactions outside the everyday set
            candidates = [ReactionEmoji(e) for e in available.get("emoji", [])]
            weights_ = [1.0] * len(candidates)
        if is_premium and available.get("custom"):
            mean = sum(weights_) / len(weights_) if weights_ else 1.0
            candidates += [ReactionCustomEmoji(d) for d in available["custom"]]
            weights_ += [mean / len(available["custom"])] * len(available["custom"])
    if not candidates:
        return None
    return rng.choices(candidates, weights=weights_)[0]


class ReactionLimiter:
    """Reactions per account per hour / per day (Redis counters)."""

    def __init__(self, redis: Redis, per_hour: int | None = None, per_day: int | None = None) -> None:
        settings = get_settings()
        self._redis = redis
        self._per_hour = settings.activity_max_reactions_per_hour if per_hour is None else per_hour
        self._per_day = settings.activity_max_reactions_per_day if per_day is None else per_day

    @staticmethod
    def _keys(account_id: int, now: datetime) -> tuple[str, str]:
        return f"tg:activity:{account_id}:h:{now:%Y%m%d%H}", f"tg:activity:{account_id}:d:{now:%Y%m%d}"

    async def allow(self, account_id: int, now: datetime | None = None) -> bool:
        hour, day = self._keys(account_id, now or datetime.now(UTC))
        used_hour, used_day = await self._redis.mget(hour, day)
        return int(used_hour or 0) < self._per_hour and int(used_day or 0) < self._per_day

    async def add(self, account_id: int, now: datetime | None = None) -> None:
        hour, day = self._keys(account_id, now or datetime.now(UTC))
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(hour).expire(hour, 2 * 3600).incr(day).expire(day, 2 * 86400)
            await pipe.execute()
