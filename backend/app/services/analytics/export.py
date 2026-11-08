"""CSV export of the statistics (ADR-028, plan level `full_export`): the same numbers as the panel, for the same period
and filters, as files for a spreadsheet. Only the user's own data (the `Scope` guarantees it)."""

import csv
import io
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.naming import account_name
from app.models import Campaign, Chat, Post, Publication, TgAccount
from app.models.enums import PublicationStatus
from app.services.analytics import stats
from app.services.analytics.stats import Scope

ROWS_LIMIT = 50_000  # sends in one file; the rest is cut and the answer says so
BOM = "﻿"  # Excel reads a CSV as UTF-8 only with it
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")

Table = tuple[list[str], list[list[Any]]]


def cell(value: Any) -> str:
    """A cell as text. Chat titles and error texts come from outside: one that a spreadsheet would run as a formula
    (`=…`, `+…`, `-…`, `@…`) gets a leading single quote, which Excel and Sheets show as plain text."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "value"):  # enum
        return str(value.value)
    text = str(value)
    return "'" + text if text.startswith(_FORMULA_START) else text


def to_csv(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> bytes:
    out = io.StringIO()
    out.write(BOM)
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(headers)
    for row in rows:
        writer.writerow([cell(v) for v in row])
    return out.getvalue().encode("utf-8")


async def publications_table(db: AsyncSession, scope: Scope, statuses: Sequence[PublicationStatus] | None = None
                             ) -> tuple[Table, bool]:  # fmt: skip
    """Every send of the period, newest first. Returns the table and whether it was cut at `ROWS_LIMIT`."""
    from app.api.v1.publications import message_url  # the same t.me link as the history list

    query = (
        select(Publication, Chat, TgAccount, Post.title, Campaign.name)
        .join(TgAccount, TgAccount.id == Publication.account_id)
        .join(Chat, Chat.id == Publication.chat_id)
        .join(Post, Post.id == Publication.post_id)
        .outerjoin(Campaign, Campaign.id == Publication.campaign_id)
        .where(*scope.where())
        .order_by(Publication.scheduled_at.desc(), Publication.id.desc())
        .limit(ROWS_LIMIT + 1)
    )
    if statuses:
        query = query.where(Publication.status.in_(statuses))
    found = (await db.execute(query)).all()
    cut = len(found) > ROWS_LIMIT
    headers = [
        "id", "planned_at", "sent_at", "status", "error_code", "error_text", "attempts", "campaign", "account",
        "chat", "chat_username", "post_id", "post_title", "is_comment", "link",
    ]  # fmt: skip
    rows = [
        [
            pub.id, pub.scheduled_at, pub.sent_at, pub.status, pub.error_code, pub.error_text, pub.attempts,
            campaign, account_name(account), chat.title, chat.username, pub.post_id, title,
            pub.reply_to_post_id is not None, message_url(chat, pub.tg_message_id, pub.reply_to_post_id),
        ]
        for pub, chat, account, title, campaign in found[:ROWS_LIMIT]
    ]  # fmt: skip
    return (headers, rows), cut


async def errors_table(db: AsyncSession, scope: Scope) -> Table:
    groups = await stats.error_groups(db, scope)
    headers = ["code", "category", "count", "accounts", "chats", "last_at"]
    return headers, [[g.code, g.category, g.count, g.accounts, g.chats, g.last_at] for g in groups]


async def accounts_table(db: AsyncSession, scope: Scope) -> Table:
    rows = await stats.account_rows(db, scope, await stats.own_accounts(db, scope))
    headers = [
        "id", "account", "status", "premium", "sent", "failed", "skipped", "queued", "success_rate_pct",
        "flood_waits", "flood_seconds", "chats_active", "chats_excluded", "chats_problem", "last_error",
    ]  # fmt: skip
    return headers, [
        [
            a.id, a.name, a.status, a.is_premium, a.totals.sent, a.totals.failed, a.totals.skipped, a.totals.queued,
            a.totals.success_rate, a.flood.count, a.flood.seconds, a.chats.active, a.chats.excluded, a.chats.problem,
            a.last_error.code if a.last_error else None,
        ]
        for a in rows
    ]  # fmt: skip


async def chats_table(db: AsyncSession, scope: Scope) -> Table:
    items, _ = await stats.chat_page(db, scope, limit=ROWS_LIMIT, offset=0)
    headers = [
        "id", "chat", "username", "type", "members", "slowmode_seconds", "accounts", "senders", "excluded", "blocked",
        "sent", "failed", "skipped", "queued", "success_rate_pct", "last_success_at", "last_error",
    ]  # fmt: skip
    return headers, [
        [
            c.id, c.title, c.username, c.type, c.members_count, c.slowmode_seconds, c.accounts, c.senders, c.excluded,
            c.blocked, c.totals.sent, c.totals.failed, c.totals.skipped, c.totals.queued, c.totals.success_rate,
            c.last_success_at, c.last_error.code if c.last_error else None,
        ]
        for c in items
    ]  # fmt: skip


async def campaigns_table(db: AsyncSession, scope: Scope) -> Table:
    where = [Campaign.user_id == scope.user_id]
    if scope.campaign_ids:
        where.append(Campaign.id.in_(scope.campaign_ids))
    campaigns = list(await db.scalars(select(Campaign).where(*where).order_by(Campaign.id)))
    rows = await stats.campaign_rows(db, scope, campaigns)
    headers = [
        "id", "campaign", "status", "schedule", "next_run_at", "last_run_at", "sent", "failed", "skipped", "queued",
        "success_rate_pct",
    ]  # fmt: skip
    return headers, [
        [
            c.id, c.name, c.status, c.schedule_type, c.next_run_at, c.last_run_at, c.totals.sent, c.totals.failed,
            c.totals.skipped, c.totals.queued, c.totals.success_rate,
        ]
        for c in rows
    ]  # fmt: skip
