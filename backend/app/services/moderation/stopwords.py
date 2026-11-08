"""The global list of stop words and forbidden domains (ADR-027).

A post that contains one is not saved and is not sent. Words and phrases match whole and without regard to case
("spam" does not hit "spammer"); a domain matches any link to it or to its subdomains."""

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import StopWord
from app.models.enums import StopWordKind
from app.services.errors import ServiceError

STOP_WORD = "STOP_WORD"
_HOST_RE = re.compile(r"(?:https?://)?(?:www\.)?((?:[a-z0-9-]+\.)+[a-z]{2,})", re.IGNORECASE)
_DOMAIN_OK = re.compile(r"^(?:[a-z0-9-]+\.)+[a-z]{2,}$")


class StopWordError(ServiceError):
    code = "INVALID_STOP_WORD"


@dataclass(frozen=True, slots=True)
class Hit:
    kind: StopWordKind
    pattern: str


def normalize(kind: StopWordKind, raw: str) -> str:
    """The stored form: lower case with single spaces; for a domain just the host without scheme, `www.` and path."""
    value = " ".join(raw.lower().split())
    if kind == StopWordKind.DOMAIN:
        host = urlparse(value if "://" in value else f"//{value}").hostname or ""
        value = host.removeprefix("www.")
        if not _DOMAIN_OK.match(value):
            raise StopWordError("Enter a domain like example.com", code="INVALID_STOP_WORD")
    elif len(value) < 2:
        raise StopWordError("The word is too short", code="INVALID_STOP_WORD")
    return value


@lru_cache(maxsize=2048)
def _word_re(pattern: str) -> re.Pattern[str]:
    body = r"\s+".join(re.escape(part) for part in pattern.split())
    return re.compile(rf"(?<!\w){body}(?!\w)", re.IGNORECASE)


def _hosts(text: str, entities: list[dict[str, Any]]) -> set[str]:
    hosts = {m.group(1).lower() for m in _HOST_RE.finditer(text)}
    for entity in entities:
        url = entity.get("url")
        if url:
            host = (urlparse(url).hostname or "").lower().removeprefix("www.")
            if host:
                hosts.add(host)
    return hosts


def find_hit(text: str, entities: list[dict[str, Any]], words: list[Hit]) -> Hit | None:
    """The first stop word the content contains, or None."""
    hosts: set[str] | None = None
    for word in words:
        if word.kind == StopWordKind.WORD:
            if _word_re(word.pattern).search(text):
                return word
        else:
            hosts = _hosts(text, entities) if hosts is None else hosts
            if any(h == word.pattern or h.endswith(f".{word.pattern}") for h in hosts):
                return word
    return None


async def load_words(db: AsyncSession) -> list[Hit]:
    rows = await db.execute(select(StopWord.kind, StopWord.pattern).order_by(StopWord.id))
    return [Hit(kind, pattern) for kind, pattern in rows]


async def find_in_content(db: AsyncSession, text: str, entities: list[dict[str, Any]]) -> Hit | None:
    return find_hit(text, entities, await load_words(db))


class StopWordFound(ServiceError):
    """Content with a stop word (a post cannot be saved)."""

    code = STOP_WORD


async def flag_variants(db: AsyncSession, variants: list[Any]) -> None:
    """Mark AI variants that contain a stop word as not ok (`issues` say which)."""
    words = await load_words(db)
    if not words:
        return
    for variant in variants:
        if variant.validation is None:
            continue
        hit = find_hit(variant.text, variant.entities, words)
        if hit is not None:
            variant.validation.error(
                STOP_WORD, "The text contains a forbidden word or link", word=hit.pattern, kind=hit.kind.value
            )


async def ensure_clean(db: AsyncSession, text: str, entities: list[dict[str, Any]]) -> None:
    hit = await find_in_content(db, text, entities)
    if hit is not None:
        raise StopWordFound(
            "The post contains a forbidden word or link", params={"word": hit.pattern, "kind": hit.kind.value}
        )
