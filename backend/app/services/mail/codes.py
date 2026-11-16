"""One-time codes from letters (ADR-053): a 6-digit code to type and a long token for the link, both for one e-mail and
one purpose (`verify`, `reset`). Only their hashes are kept, in Redis, with a lifetime; 5 wrong codes end the code."""

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from typing import Any

from app.core.config import get_settings

MAX_ATTEMPTS = 5
RESEND_SECONDS = 60
SENDS_PER_DAY = 10


def _h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _key(kind: str, purpose: str, email: str) -> str:
    return f"mail:{kind}:{purpose}:{_h(email)[:32]}"


@dataclass(frozen=True)
class Issued:
    code: str
    token: str


class TooSoon(Exception):
    def __init__(self, seconds: int) -> None:
        super().__init__(f"wait {seconds} s")
        self.seconds = seconds


class EmailCodes:
    def __init__(self, redis: Any) -> None:
        self._r = redis

    async def issue(self, purpose: str, email: str) -> Issued:
        """A new code (the previous one stops working). `TooSoon` within a minute of the last letter or after the
        daily number of letters for this address."""
        cool = _key("cool", purpose, email)
        if not await self._r.set(cool, "1", ex=RESEND_SECONDS, nx=True):
            ttl = await self._r.ttl(cool)
            raise TooSoon(max(int(ttl or RESEND_SECONDS), 1))
        day = _key("day", purpose, email)
        sent = await self._r.incr(day)
        if sent == 1:
            await self._r.expire(day, 86400)
        if sent > SENDS_PER_DAY:
            raise TooSoon(int(await self._r.ttl(day) or 86400))
        issued = Issued(code=f"{secrets.randbelow(10**6):06d}", token=secrets.token_urlsafe(32))
        record = {"code": _h(issued.code), "token": _h(issued.token), "attempts": 0}
        minutes = get_settings().email_code_minutes
        await self._r.set(_key("code", purpose, email), json.dumps(record), ex=minutes * 60)
        return issued

    async def check(self, purpose: str, email: str, *, code: str | None = None, token: str | None = None) -> str:
        """`ok` (the code is used up), `invalid` or `expired` (none, or too many wrong attempts)."""
        key = _key("code", purpose, email)
        raw = await self._r.get(key)
        if raw is None:
            return "expired"
        record = json.loads(raw)
        given = (code or "").strip().replace(" ", "")
        if token:
            ok = hmac.compare_digest(_h(token), record["token"])
        else:
            ok = len(given) == 6 and given.isdigit() and hmac.compare_digest(_h(given), record["code"])
        if ok:
            await self._r.delete(key)
            return "ok"
        record["attempts"] += 1
        if record["attempts"] >= MAX_ATTEMPTS:
            await self._r.delete(key)
            return "expired"
        ttl = await self._r.ttl(key)
        await self._r.set(key, json.dumps(record), ex=max(int(ttl or 1), 1))
        return "invalid"
