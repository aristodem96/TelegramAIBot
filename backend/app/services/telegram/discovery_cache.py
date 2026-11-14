"""A small cache for the topic search (ADR-042): it saves requests of the user's account, it never decides anything.

What is cached and for how long:
- search results of a query (6 h), the discussion group of a channel (6 h), similar channels of a channel (12 h):
  they change slowly, and re-running a topic (a changed filter, a retry after a FloodWait) asks Telegram nothing new;
- the liveness numbers of a group (2 h): the numbers are of a sample of recent messages, two hours old is still true;
- the search queries the AI made for a topic (7 days, shared by everybody: no account data in them).

What keeps it safe:
- Everything that carries an `access_hash` is kept per account: the hash is valid for the account that got it only.
- Only finished answers are stored (a query that ended in a FloodWait or an error is not).
- Redis failing, or a broken entry, is a miss: the search goes on as if there was no cache.
- "Fresh search" (`refresh`) reads nothing from the cache and writes the new answers over the old ones.
- The AI ratings are not cached (they depend on the user's topic wording) and a cache hit still counts as a search in
  the plan's daily limit: the cache saves Telegram requests, not the plan's rules."""

import hashlib
import json
import logging
from typing import Any

log = logging.getLogger(__name__)

QUERY_TTL = 6 * 3600
LINKED_TTL = 6 * 3600
SIMILAR_TTL = 12 * 3600
HISTORY_TTL = 2 * 3600
KEYWORDS_TTL = 7 * 24 * 3600
MAX_VALUE_BYTES = 200_000  # a value bigger than this is not stored


def _digest(text: str) -> str:
    return hashlib.sha1(" ".join(text.lower().split()).encode()).hexdigest()[:20]


class DiscoveryCache:
    """`redis=None` (or a failing Redis) makes every call a miss."""

    def __init__(self, redis: Any | None, account_id: int, *, refresh: bool = False) -> None:
        self.redis, self.account_id, self.refresh = redis, account_id, refresh
        self.hits = 0
        self.misses = 0

    def _key(self, kind: str, key: str, *, shared: bool) -> str:
        scope = "all" if shared else f"a{self.account_id}"
        return f"discovery:cache:{kind}:{scope}:{_digest(key)}"

    async def get(self, kind: str, key: str, *, shared: bool = False) -> Any | None:
        if self.redis is None or self.refresh:
            return None
        try:
            raw = await self.redis.get(self._key(kind, key, shared=shared))
            if raw is None:
                self.misses += 1
                return None
            value = json.loads(raw)
        except Exception as exc:  # noqa: BLE001 - a broken cache must never break the search
            log.debug("Discovery cache read failed: %s", exc)
            self.misses += 1
            return None
        self.hits += 1
        return value

    async def put(self, kind: str, key: str, value: Any, ttl: int, *, shared: bool = False) -> None:
        if self.redis is None:
            return
        try:
            raw = json.dumps(value, ensure_ascii=False)
            if len(raw) <= MAX_VALUE_BYTES:
                await self.redis.set(self._key(kind, key, shared=shared), raw, ex=ttl)
        except Exception as exc:  # noqa: BLE001
            log.debug("Discovery cache write failed: %s", exc)
