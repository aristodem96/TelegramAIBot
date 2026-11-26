"""Automatic problems (ADR-025): every scan computes the set of problems that exist *now* from the database and
reconciles it with the open `Problem` rows: new ones open, known ones are refreshed, those whose cause is gone close."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import (
    AccountChat,
    AccountEvent,
    Campaign,
    CampaignAccount,
    CampaignPost,
    Chat,
    Post,
    Problem,
    Publication,
    TgAccount,
)
from app.models.enums import (
    AccountEventType,
    AccountStatus,
    CampaignStatus,
    ProblemSeverity,
    ProblemType,
    PublicationStatus,
)
from app.services.billing.alerts import detect_billing
from app.services.telegram.accounts import NO_CONNECTION
from app.services.telegram.freeze import FROZEN

T = ProblemType
SEVERITY = {
    T.ACCOUNT_DEAD: ProblemSeverity.CRITICAL,
    T.ACCOUNT_NO_CONNECTION: ProblemSeverity.CRITICAL,
    T.ACCOUNT_FROZEN: ProblemSeverity.CRITICAL,
    T.PEER_FLOOD: ProblemSeverity.CRITICAL,
    T.CHAT_ACCESS_LOST: ProblemSeverity.SERIOUS,
    T.CHAT_MEDIA_FORBIDDEN: ProblemSeverity.SERIOUS,
    T.CAMPAIGN_ERROR_STREAK: ProblemSeverity.SERIOUS,
    T.PREMIUM_LOST: ProblemSeverity.SERIOUS,
    T.PREMIUM_MISMATCH: ProblemSeverity.SERIOUS,
    T.FLOOD_WAIT_FREQUENT: ProblemSeverity.WARNING,
    T.SUBSCRIPTION_EXPIRED: ProblemSeverity.CRITICAL,
    T.SUBSCRIPTION_EXPIRING: ProblemSeverity.WARNING,
    T.PLAN_LIMIT: ProblemSeverity.WARNING,
    T.PREMIUM_EXPIRING: ProblemSeverity.WARNING,
}
SEVERITY_ORDER = {ProblemSeverity.CRITICAL: 0, ProblemSeverity.SERIOUS: 1, ProblemSeverity.WARNING: 2}
PEER_FLOOD_CODES = ("PEER_FLOOD", "ACCOUNT_RESTRICTED")
MEDIA_CODES = ("MEDIA_FORBIDDEN", "LINKS_FORBIDDEN")
WINDOW = timedelta(hours=24)  # how far back "recent" errors and FloodWaits count


@dataclass
class Found:
    user_id: int
    type: ProblemType
    account_id: int | None = None
    chat_id: int | None = None
    campaign_id: int | None = None
    variant: str = ""  # tells apart problems of one type that share the ids (billing: the limit kind)
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        key = f"{self.type.value}:{self.user_id}:{self.account_id or 0}:{self.chat_id or 0}:{self.campaign_id or 0}"
        return f"{key}:{self.variant}" if self.variant else key


async def detect(db: AsyncSession, now: datetime) -> list[Found]:
    """Every problem that exists at `now`, for all users."""
    settings = get_settings()
    found: list[Found] = []

    # Account problems.
    for acc in await db.scalars(select(TgAccount).where(TgAccount.status == AccountStatus.DEAD)):
        found.append(Found(acc.user_id, T.ACCOUNT_DEAD, account_id=acc.id))
    for acc in await db.scalars(
        select(TgAccount).where(
            TgAccount.status.in_([AccountStatus.ACTIVE, AccountStatus.PAUSED]), TgAccount.last_error == NO_CONNECTION
        )
    ):
        found.append(Found(acc.user_id, T.ACCOUNT_NO_CONNECTION, account_id=acc.id,
                           details={"proxy": acc.proxy_enc is not None}))  # fmt: skip
    for acc in await db.scalars(
        select(TgAccount).where(TgAccount.status == AccountStatus.PAUSED, TgAccount.last_error == FROZEN)
    ):  # ADR-065: deleted at `until` unless the appeal wins
        found.append(Found(acc.user_id, T.ACCOUNT_FROZEN, account_id=acc.id,
                           details={"until": acc.frozen_until.isoformat() if acc.frozen_until else None,
                                    "appeal_url": acc.freeze_appeal_url}))  # fmt: skip
    for acc in await db.scalars(
        select(TgAccount).where(TgAccount.status == AccountStatus.PAUSED, TgAccount.last_error.in_(PEER_FLOOD_CODES))
    ):
        found.append(Found(acc.user_id, T.PEER_FLOOD, account_id=acc.id, details={"code": acc.last_error}))

    # Lost access: the account is in the pool but Telegram refuses writing there.
    rows = await db.execute(
        select(AccountChat, TgAccount.user_id, Chat.title)
        .join(TgAccount, TgAccount.id == AccountChat.account_id)
        .join(Chat, Chat.id == AccountChat.chat_id)
        .where(
            AccountChat.is_member.is_(True),
            AccountChat.is_excluded.is_(False),
            AccountChat.write_forbidden_errors > 0,
            TgAccount.status != AccountStatus.DEAD,
        )
    )
    for link, user_id, title in rows:
        found.append(
            Found(
                user_id,
                T.CHAT_ACCESS_LOST,
                link.account_id,
                link.chat_id,
                details={"title": title, "errors": link.write_forbidden_errors},
            )  # fmt: skip
        )

    # Posts with media / links refused by the chat (recent failures).
    rows = await db.execute(
        select(Publication.user_id, Publication.account_id, Publication.chat_id, func.count(), Chat.title)
        .join(Chat, Chat.id == Publication.chat_id)
        .where(
            ~exists().where(  # left or excluded from sending since: nothing more to do about it
                AccountChat.account_id == Publication.account_id,
                AccountChat.chat_id == Publication.chat_id,
                AccountChat.is_member.is_(False) | AccountChat.is_excluded.is_(True),
            ),
            Publication.status == PublicationStatus.FAILED,
            Publication.error_code.in_(MEDIA_CODES),
            Publication.scheduled_at >= now - WINDOW,
        )
        .group_by(Publication.user_id, Publication.account_id, Publication.chat_id, Chat.title)
    )
    for user_id, account_id, chat_id, n, title in rows:
        found.append(Found(user_id, T.CHAT_MEDIA_FORBIDDEN, account_id, chat_id, details={"title": title, "count": n}))

    # An active campaign whose latest finished sends all failed.
    n = settings.problem_campaign_streak
    for campaign in await db.scalars(select(Campaign).where(Campaign.status == CampaignStatus.ACTIVE)):
        last = list(
            await db.scalars(
                select(Publication.status)
                .where(
                    Publication.campaign_id == campaign.id,
                    Publication.status.in_([PublicationStatus.SENT, PublicationStatus.FAILED]),
                )
                .order_by(Publication.scheduled_at.desc(), Publication.id.desc())
                .limit(n)
            )
        )
        if len(last) == n and all(s == PublicationStatus.FAILED for s in last):
            found.append(Found(campaign.user_id, T.CAMPAIGN_ERROR_STREAK, campaign_id=campaign.id,
                               details={"name": campaign.name, "count": n}))  # fmt: skip

    # Premium posts (without the plain-emoji fallback) given to accounts without Premium.
    has_premium_post = exists().where(
        CampaignPost.campaign_id == Campaign.id,
        Post.id == CampaignPost.post_id,
        Post.has_premium_content.is_(True),
        Post.premium_fallback.is_(False),
    )
    rows = (
        await db.execute(
            select(Campaign.id, Campaign.user_id, Campaign.name, TgAccount.id)
            .join(CampaignAccount, CampaignAccount.campaign_id == Campaign.id)
            .join(TgAccount, TgAccount.id == CampaignAccount.account_id)
            .where(
                Campaign.status == CampaignStatus.ACTIVE,
                TgAccount.is_premium.is_(False),
                TgAccount.status != AccountStatus.DEAD,
                has_premium_post,
            )  # fmt: skip
        )
    ).all()
    lost: set[int] = set()
    if rows:
        events = await db.execute(
            select(AccountEvent.account_id, AccountEvent.data)
            .where(
                AccountEvent.account_id.in_({r[3] for r in rows}), AccountEvent.type == AccountEventType.PREMIUM_CHANGED
            )
            .order_by(AccountEvent.created_at, AccountEvent.id)
        )
        latest = {account_id: bool((data or {}).get("is_premium")) for account_id, data in events}  # the last one wins
        lost = {a for a, premium in latest.items() if not premium}
    for campaign_id, user_id, name, account_id in rows:
        kind = T.PREMIUM_LOST if account_id in lost else T.PREMIUM_MISMATCH
        found.append(Found(user_id, kind, account_id, campaign_id=campaign_id, details={"name": name}))

    # Frequent FloodWait.
    rows = await db.execute(
        select(TgAccount.user_id, AccountEvent.account_id, func.count())
        .join(TgAccount, TgAccount.id == AccountEvent.account_id)
        .where(AccountEvent.type == AccountEventType.FLOOD_WAIT, AccountEvent.created_at >= now - WINDOW)
        .group_by(TgAccount.user_id, AccountEvent.account_id)
        .having(func.count() >= settings.problem_flood_count)
    )
    for user_id, account_id, count in rows:
        found.append(Found(user_id, T.FLOOD_WAIT_FREQUENT, account_id, details={"count": count}))

    # Premium ends soon (the end given by the user, ADR-034).
    for acc in await db.scalars(
        select(TgAccount).where(
            TgAccount.is_premium.is_(True),
            TgAccount.status != AccountStatus.DEAD,
            TgAccount.premium_until.is_not(None),
            TgAccount.premium_until <= now + timedelta(days=settings.premium_expiring_days),
        )
    ):
        until = acc.premium_until
        found.append(Found(acc.user_id, T.PREMIUM_EXPIRING, acc.id, details={"until": until.isoformat()}))

    # Subscription and plan limits (ADR-026).
    for b in await detect_billing(db, now):
        found.append(Found(b.user_id, b.type, variant=b.variant, details=b.details))
    return found


CHAT_PROBLEMS = (T.CHAT_ACCESS_LOST, T.CHAT_MEDIA_FORBIDDEN)


async def close_chat_problems(db: AsyncSession, pairs: list[tuple[int, int]], resolution: str) -> int:
    """The account left the chat or it was excluded from sending: its chat problems close at once, not at the next
    reconciliation (up to 5 minutes later, the panel showed them as if nothing happened). Caller commits."""
    closed = 0
    now = datetime.now(UTC)
    for account_id, chat_id in pairs:
        for row in await db.scalars(
            select(Problem).where(
                Problem.resolved_at.is_(None),
                Problem.type.in_(CHAT_PROBLEMS),
                Problem.account_id == account_id,
                Problem.chat_id == chat_id,
            )
        ):
            row.resolved_at, row.resolution = now, resolution
            closed += 1
    return closed


async def reconcile(db: AsyncSession, now: datetime) -> tuple[int, int]:
    """Bring the open problems in line with reality. Returns (opened, resolved). The caller commits."""
    current = {f.key: f for f in await detect(db, now)}
    open_rows = {p.key: p for p in await db.scalars(select(Problem).where(Problem.resolved_at.is_(None)))}
    opened = resolved = 0
    for key, f in current.items():
        row = open_rows.get(key)
        if row is None:
            db.add(
                Problem(
                    user_id=f.user_id,
                    key=key,
                    type=f.type,
                    severity=SEVERITY[f.type],
                    account_id=f.account_id,
                    chat_id=f.chat_id,
                    campaign_id=f.campaign_id,
                    details=f.details,
                    opened_at=now,
                    last_seen_at=now,
                )  # fmt: skip
            )
            opened += 1
        else:
            row.details, row.last_seen_at = f.details, now
    for key, row in open_rows.items():
        if key not in current:
            row.resolved_at, row.resolution = now, "auto"
            resolved += 1
    return opened, resolved
