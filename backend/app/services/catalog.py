"""The catalog of groups and folders (ADR-031): the administration fills it, Business users join from it.

Links never leave the server for users: they see titles, topics, members and folder contents, and joining goes
through an ordinary JoinTask whose links are shown as entry titles."""

import asyncio
import logging
import random
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountChat, CatalogEntry, Chat, DiscoveryCandidate, JoinTask, TgAccount
from app.models.enums import AccountStatus, CatalogKind, SpamStatus
from app.services.billing.limits import BillingLimitError, SubscriptionExpired, enforced
from app.services.billing.subscription import get_entitlement
from app.services.telegram.accounts import DEAD_SESSION_ERRORS
from app.services.telegram.join_links import LinkError, LinkKind, parse_link
from app.services.telegram.joiner import LinkPreview, classify_join_error, create_join_task, preview_link
from app.workers import queues

log = logging.getLogger(__name__)

CATALOG_LOCKED = "CATALOG_LOCKED"
NO_CHECKER = "NO_CHECKER"  # no service account could check the link (none active, or all of them failed)
CHECKERS = 5  # accounts that check links at once
SPARE_CHECKERS = 10  # more accounts to take over when one fails
CHECK_PAUSE = 3.0  # seconds between two lookups of one account (username lookups are limited)
CATALOG_PLAN = "business"  # the plan named in the "available in …" hint
GROUP_KINDS = (CatalogKind.GROUP, CatalogKind.CHANNEL)


class CatalogLocked(BillingLimitError):
    """The plan does not include the catalog; `params.plan` names the plan that does."""

    code = CATALOG_LOCKED


def _now() -> datetime:
    return datetime.now(UTC)


async def require_catalog(db: AsyncSession, user_id: int) -> None:
    """Business only; an ended subscription closes the catalog (chats joined before stay)."""
    if not enforced():
        return
    ent = await get_entitlement(db, user_id)
    if not ent.plan.catalog:
        raise CatalogLocked("The catalog is part of the Business plan", params={"plan": CATALOG_PLAN})
    if not ent.is_running:
        raise SubscriptionExpired("The subscription has ended", params={"active_until": str(ent.active_until)})


# ---- the administration ----


@dataclass(slots=True)
class AddResult:
    added: list[CatalogEntry]
    skipped: list[tuple[str, str]]  # (what was typed, reason: INVALID_LINK / EXISTS)


async def add_entries(
    db: AsyncSession, links: list[str], *, topic: str | None, tags: list[str], created_by: int
) -> AddResult:
    """New unpublished entries (the check fills title, members, type); duplicates are skipped."""
    result = AddResult([], [])
    seen: set[str] = set()
    for raw in links:
        raw = raw.strip()
        if not raw:
            continue
        try:
            link = parse_link(raw)
        except LinkError:
            result.skipped.append((raw, "INVALID_LINK"))
            continue
        key = str(link)
        if key in seen or await db.scalar(select(CatalogEntry.id).where(CatalogEntry.link == key)):
            result.skipped.append((raw, "EXISTS"))
            continue
        seen.add(key)
        entry = CatalogEntry(
            kind=CatalogKind.FOLDER if link.kind == LinkKind.CHATLIST else CatalogKind.UNKNOWN,
            link=key,
            title="",
            topic=clean_topic(topic),
            tags=clean_tags(tags),
            chats=[],
            published=False,
            needs_check=False,
            request_needed=False,
            created_by=created_by,
        )
        db.add(entry)
        result.added.append(entry)
    await db.flush()
    return result


COMMENTS_OF = {"uk": "Група обговорення каналу «{channel}»", "ru": "Группа обсуждения канала «{channel}»",
               "en": "Discussion group of the channel “{channel}”"}  # fmt: skip


async def add_from_candidates(
    db: AsyncSession, candidates: list[DiscoveryCandidate], *, topic: str | None, language: str | None, created_by: int
) -> AddResult:
    """Hidden entries from the groups of a topic search (9.31e): title, members and chat id come from the search, so
    they count as checked and can be published at once. A group already in the catalog is skipped."""
    result = AddResult([], [])
    now = _now()
    for c in candidates:
        key = str(parse_link(f"@{c.username}"))
        taken = await db.scalar(
            select(CatalogEntry.id).where((CatalogEntry.link == key) | (CatalogEntry.tg_chat_id == c.tg_chat_id))
        )
        if taken or any(e.link == key for e in result.added):
            result.skipped.append((key, "EXISTS"))
            continue
        comments = (
            COMMENTS_OF.get(language or "", COMMENTS_OF["en"]).format(channel=c.channel_title)
            if c.channel_title
            else None
        )
        entry = CatalogEntry(
            kind=CatalogKind.GROUP,
            link=key,
            title=c.title,
            description=comments,
            topic=clean_topic(topic),
            tags=["comments"] if c.channel_title else [],
            members_count=c.members_count,
            tg_chat_id=c.tg_chat_id,
            chats=[],
            published=False,
            needs_check=False,
            request_needed=False,
            checked_at=now,
            created_by=created_by,
        )
        db.add(entry)
        result.added.append(entry)
    await db.flush()
    return result


def clean_topic(topic: str | None) -> str | None:
    return " ".join((topic or "").split())[:64] or None


def clean_tags(tags: list[str]) -> list[str]:
    out: list[str] = []
    for tag in tags:
        tag = " ".join(tag.strip().lstrip("#").split())[:40].lower()
        if tag and tag not in out:
            out.append(tag)
    return out[:20]


def apply_check(entry: CatalogEntry, preview: LinkPreview | None, error: str | None, now: datetime) -> None:
    """Store what a check found: title (unless the admin wrote one), type, members, folder chats; or the error."""
    entry.checked_at = now
    if preview is None:
        entry.needs_check, entry.check_error = True, error
        return
    entry.needs_check, entry.check_error = False, None
    if not entry.title:
        entry.title = (preview.title or "")[:255]
    entry.request_needed = preview.request_needed
    if preview.link.kind == LinkKind.CHATLIST:
        entry.kind = CatalogKind.FOLDER
        entry.chats = [{"tg_chat_id": c.tg_chat_id, "title": c.title} for c in preview.chats]
        return
    entry.kind = CatalogKind.CHANNEL if preview.broadcast else CatalogKind.GROUP
    entry.members_count = preview.members_count
    if preview.tg_chat_id is not None:
        entry.tg_chat_id = preview.tg_chat_id


async def pick_checkers(db: AsyncSession, count: int, now: datetime | None = None) -> list[TgAccount]:
    """Active accounts of the service, at random, to check links (username lookups are limited per account). Only the
    accounts of this worker process: it may connect no other (ADR-068)."""
    now = now or _now()
    accounts = [
        a
        for a in await db.scalars(select(TgAccount).where(TgAccount.status == AccountStatus.ACTIVE))
        if queues.owned_here(a.id)
        and not (a.paused_until and a.paused_until > now)
        and a.spam_status != SpamStatus.BLOCKED
        and not (a.spam_status == SpamStatus.LIMITED and (a.spam_until is None or a.spam_until > now))
    ]
    random.shuffle(accounts)
    return accounts[: max(1, count)]


@dataclass(slots=True)
class CheckResult:
    done: list[tuple[int, LinkPreview | None, str | None]] = field(default_factory=list)  # (entry, preview, link error)
    left: dict[int, str] = field(default_factory=dict)  # entry -> why nobody could check it


async def check_links(
    pool: Any, links: dict[int, str], accounts: list[TgAccount], pause: float = CHECK_PAUSE
) -> CheckResult:
    """Check catalog links with the pool's connections. The links wait in one queue: when an account cannot go on
    (dead session, FloodWait, network), the next spare account takes over; what is left gets the reason."""
    result = CheckResult()
    queue: deque[int] = deque(links)
    spare: deque[TgAccount] = deque(accounts)
    trouble: list[str] = []

    async def use(account: TgAccount) -> None:
        try:
            async with pool.client(account) as client:
                first = True
                while queue:
                    entry_id = queue.popleft()
                    if not first:
                        await asyncio.sleep(pause)
                    first = False
                    try:
                        result.done.append((entry_id, await preview_link(client, parse_link(links[entry_id])), None))
                    except Exception as exc:  # noqa: BLE001 - classified: the link's fault or the account's
                        info = classify_join_error(exc)
                        if info.action != "item":  # the account's trouble: give the link back, stop this account
                            queue.appendleft(entry_id)
                            trouble.append(info.code)
                            log.info("Catalog check by account %s stopped: %s", account.id, info.code)
                            return
                        result.done.append((entry_id, None, info.code))
        except Exception as exc:  # noqa: BLE001 - could not connect: dead session, busy, network
            trouble.append("SESSION_DEAD" if isinstance(exc, DEAD_SESSION_ERRORS) else "ACCOUNT_UNAVAILABLE")
            log.info("Catalog check: account %s unavailable: %s", account.id, type(exc).__name__)

    async def worker() -> None:
        while queue and spare:
            await use(spare.popleft())

    await asyncio.gather(*(worker() for _ in range(min(CHECKERS, len(links), len(accounts)))))
    reason = NO_CHECKER if not trouble else trouble[-1]
    result.left = {entry_id: reason for entry_id in queue}
    return result


def mark_unchecked(entry: CatalogEntry, reason: str) -> None:
    """Nobody could check the link (not the link's fault): the admin sees why and can check again."""
    entry.check_error = reason


# ---- users ----


async def topics(db: AsyncSession, published_only: bool = True) -> list[str]:
    query = select(CatalogEntry.topic).where(CatalogEntry.topic.is_not(None)).distinct()
    if published_only:
        query = query.where(CatalogEntry.published.is_(True), CatalogEntry.needs_check.is_(False))
    return sorted(t for t in await db.scalars(query) if t)


def matches(entry: CatalogEntry, q: str) -> bool:
    q = q.strip().lower().lstrip("#")
    if not q:
        return True
    text = " ".join([entry.title, entry.description or "", entry.topic or "", *entry.tags]).lower()
    return q in text


async def visible_entries(
    db: AsyncSession, *, folders: bool, topic: str | None = None, q: str = ""
) -> list[CatalogEntry]:
    query = select(CatalogEntry).where(CatalogEntry.published.is_(True), CatalogEntry.needs_check.is_(False))
    query = query.where(CatalogEntry.kind == CatalogKind.FOLDER if folders else CatalogEntry.kind.in_(GROUP_KINDS))
    if topic:
        query = query.where(CatalogEntry.topic == topic)
    entries = await db.scalars(query.order_by(func.coalesce(CatalogEntry.members_count, 0).desc(), CatalogEntry.id))
    return [e for e in entries if matches(e, q)]


def _chat_ids(entry: CatalogEntry) -> list[int]:
    if entry.kind == CatalogKind.FOLDER:
        return [int(c["tg_chat_id"]) for c in entry.chats if c.get("tg_chat_id") is not None]
    return [entry.tg_chat_id] if entry.tg_chat_id is not None else []


async def memberships(db: AsyncSession, account_ids: list[int], entries: list[CatalogEntry]) -> dict[int, set[int]]:
    """tg chat id -> the given accounts that are members (from synced chats)."""
    ids = {i for e in entries for i in _chat_ids(e)}
    if not ids or not account_ids:
        return {}
    rows = await db.execute(
        select(Chat.tg_chat_id, AccountChat.account_id)
        .join(AccountChat, AccountChat.chat_id == Chat.id)
        .where(Chat.tg_chat_id.in_(ids), AccountChat.account_id.in_(account_ids), AccountChat.is_member.is_(True))
    )
    out: dict[int, set[int]] = {}
    for tg_id, account_id in rows:
        out.setdefault(tg_id, set()).add(account_id)
    return out


def accounts_in(entry: CatalogEntry, members: dict[int, set[int]]) -> set[int]:
    """Accounts already in a group / channel, or in every chat of a folder."""
    ids = _chat_ids(entry)
    if not ids:
        return set()
    sets = [members.get(i, set()) for i in ids]
    return set.intersection(*sets)


async def user_accounts(db: AsyncSession, user_id: int) -> list[TgAccount]:
    return list(
        await db.scalars(
            select(TgAccount)
            .where(
                TgAccount.user_id == user_id,
                TgAccount.status.not_in((AccountStatus.DEAD, AccountStatus.DISCONNECTED)),
            )
            .order_by(TgAccount.id)
        )
    )


class CatalogJoinError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


async def join_entries(
    db: AsyncSession,
    user_id: int,
    entry_ids: list[int],
    account_ids: list[int],
    interval_seconds: int | None = None,
) -> JoinTask:
    """An ordinary join task of the user's own accounts; accounts already in a chat are left out."""
    await require_catalog(db, user_id)
    entries = list(
        await db.scalars(
            select(CatalogEntry).where(
                CatalogEntry.id.in_(entry_ids),
                CatalogEntry.published.is_(True),
                CatalogEntry.needs_check.is_(False),
            )
        )
    )
    if len(entries) != len(set(entry_ids)):
        raise CatalogJoinError("ENTRY_NOT_FOUND", "Some catalog entries are no longer available")
    members = await memberships(db, account_ids, entries)
    skip = {(account_id, e.link) for e in entries for account_id in accounts_in(e, members)}
    try:
        return await create_join_task(
            db,
            user_id,
            account_ids,
            [e.link for e in entries],
            interval_seconds=interval_seconds,
            hidden_links={e.link: e.title or f"#{e.id}" for e in entries},
            catalog_entries={e.link: e.id for e in entries},
            skip=skip,
        )
    except ValueError as exc:
        if "already in" in str(exc):
            raise CatalogJoinError("ALREADY_JOINED", str(exc)) from exc
        raise
