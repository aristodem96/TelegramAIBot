"""Creating, editing and controlling campaigns (the panel wizard). Callers commit.

`create_campaign` / `update_campaign` take the fields as a dict of what the user set (`None` values are real values for
nullable fields, absent keys stay unchanged); lists (`post_ids`, `account_ids`, `targets`) replace the old ones.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import ceil
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AccountChat,
    AiTemplate,
    AutoReplyTemplate,
    Campaign,
    CampaignAccount,
    CampaignDue,
    CampaignPost,
    CampaignTarget,
    Post,
    Publication,
    TgAccount,
)
from app.models.enums import (
    ActivityScope,
    CampaignAiMode,
    CampaignStatus,
    LimitKind,
    PostRotation,
    PublicationStatus,
    RecipientStatus,
    Restriction,
    ScheduleType,
    SenderMode,
    TargetMode,
)
from app.services.billing.limits import check_feature, check_limit, require_running
from app.services.errors import ServiceError
from app.services.events import audit
from app.services.posting import direct as direct_service
from app.services.posting.load import TargetPlan, estimate_load
from app.services.posting.planner import comment_range
from app.services.posting.schedule import (
    MAX_INTERVAL_SECONDS,
    MIN_INTERVAL_SECONDS,
    ScheduleError,
    next_run,
    shortest_gap_seconds,
)

NAME_MAX = 255
AI_BUFFER_MAX = 10
RUN_AT_TOLERANCE = timedelta(minutes=1)  # a one-time campaign may start "now" even if the form was filled a bit earlier

# Plain fields and how to coerce them: enum class, or a validator for the rest.
_ENUMS: dict[str, type] = {
    "target_mode": TargetMode,
    "sender_mode": SenderMode,
    "post_rotation": PostRotation,
    "schedule_type": ScheduleType,
    "ai_mode": CampaignAiMode,
    "activity_scope": ActivityScope,
}
_PLAIN = {
    "allow_fallback",
    "run_at",
    "interval_seconds",
    "cron",
    "timezone",
    "starts_at",
    "ends_at",
    "comment_post_offset",
    "comment_post_offset_to",
    "skip_already_commented",
    "pin",
    "silent",
    "delete_previous",
    "pause_min_seconds",
    "pause_max_seconds",
    "idle_activity",
    "activity_reaction_chance",
    "activity_chat_ids",
    "ai_template_id",
    "ai_buffer",
    "auto_reply_template_id",
}
# Fields where None is a real value (cleared); for the others None means "not given".
_NULLABLE = {
    "run_at", "interval_seconds", "cron", "starts_at", "ends_at", "pause_min_seconds", "pause_max_seconds",
    "activity_chat_ids", "ai_template_id", "auto_reply_template_id", "comment_post_offset_to",
}  # fmt: skip
_SCHEDULE_FIELDS = {"schedule_type", "run_at", "interval_seconds", "cron", "timezone", "starts_at", "ends_at"}
_LISTS = {"post_ids", "account_ids", "targets"}
FIELDS = {"name", *_ENUMS, *_PLAIN, *_LISTS}


class CampaignError(ServiceError):
    code = "CAMPAIGN_ERROR"


@dataclass(slots=True)
class TargetInput:
    chat_id: int
    enabled: bool = True
    account_id: int | None = None  # FIXED sender mode
    comment_post_offset: int | None = None  # overrides the campaign value for this channel
    comment_post_offset_to: int | None = None  # with it: a range of posts for this channel


def _now() -> datetime:
    return datetime.now(UTC)


def _fail(message: str, code: str, **params: Any) -> CampaignError:
    return CampaignError(message, code=code, params=params)


# ---- validation ----


def _check_scalars(values: Mapping[str, Any]) -> None:
    if "name" in values and not (values["name"] or "").strip():
        raise _fail("Campaign name is required", "NAME_REQUIRED")
    if "name" in values and len(values["name"].strip()) > NAME_MAX:
        raise _fail("Campaign name is too long", "NAME_TOO_LONG", max=NAME_MAX)
    if values.get("timezone"):
        try:
            ZoneInfo(values["timezone"])
        except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
            raise _fail("Unknown time zone", "INVALID_TIMEZONE", timezone=values["timezone"]) from exc
    for key, low, high in (
        ("comment_post_offset", 1, 100),
        ("comment_post_offset_to", 1, 100),
        ("activity_reaction_chance", 0, 100),
        ("pause_min_seconds", 0, 86400),
        ("pause_max_seconds", 0, 86400),
        ("interval_seconds", MIN_INTERVAL_SECONDS, MAX_INTERVAL_SECONDS),
    ):
        value = values.get(key)
        if value is not None and not low <= value <= high:
            raise _fail(f"{key} must be between {low} and {high}", "VALUE_OUT_OF_RANGE", field=key, min=low, max=high)
    lo, hi = values.get("pause_min_seconds"), values.get("pause_max_seconds")
    if lo is not None and hi is not None and lo > hi:
        raise _fail("Minimal pause is greater than maximal", "PAUSE_RANGE_INVALID")
    starts, ends = values.get("starts_at"), values.get("ends_at")
    if starts and ends and ends <= starts:
        raise _fail("The end is not after the start", "END_BEFORE_START")
    for key in ("run_at", "starts_at", "ends_at"):
        if values.get(key) is not None and values[key].tzinfo is None:
            raise _fail(f"{key} must contain a time zone", "NAIVE_DATETIME", field=key)


def _schedule_kwargs(campaign: Campaign) -> dict[str, Any]:
    return {
        "run_at": campaign.run_at,
        "interval_seconds": campaign.interval_seconds,
        "cron": campaign.cron,
        "timezone": campaign.timezone,
        "starts_at": campaign.starts_at,
        "ends_at": campaign.ends_at,
    }


def _check_schedule(campaign: Campaign) -> None:
    """The schedule must be complete for its type (a bad cron / missing interval is reported before saving)."""
    if campaign.schedule_type == ScheduleType.ONCE and campaign.run_at is None:
        return  # "start now": run_at is filled when the campaign starts
    try:
        next_run(campaign.schedule_type, _now(), **_schedule_kwargs(campaign))
    except ScheduleError as exc:
        raise CampaignError(str(exc), code="INVALID_SCHEDULE") from exc


@dataclass(slots=True)
class LoadReport:
    gap_seconds: int | None  # the shortest time between runs; None: the schedule does not repeat
    required_seconds: int  # one round over all chats for the busiest account (pause and limits)
    sends_per_account: int
    pause_seconds: int
    account_id: int | None
    wanted_seconds: int = 0  # the pause asked for; less than pause_seconds = the hourly limit slows the account down
    limit_per_hour: int = 0
    limit_per_day: int = 0


async def evaluate_schedule_load(db: AsyncSession, campaign: Campaign) -> LoadReport:
    """How long one round takes for the busiest account (`campaign` may be a transient draft of the form). Only shown:
    runs that come more often never pile sends up, the planner skips chats still waiting (ADR-040)."""
    try:
        gap = shortest_gap_seconds(
            campaign.schedule_type,
            interval_seconds=campaign.interval_seconds,
            cron=campaign.cron,
            timezone=campaign.timezone,
        )
    except ScheduleError as exc:
        raise CampaignError(str(exc), code="INVALID_SCHEDULE") from exc
    load = await estimate_load(
        db,
        campaign.user_id,
        account_ids=[ca.account_id for ca in campaign.accounts],
        targets=[
            TargetPlan(t.chat_id, t.enabled, t.account_id, comments=last - first + 1)
            for t in campaign.targets
            for first, last in [comment_range(campaign, t)]
        ],
        target_mode=campaign.target_mode,
        sender_mode=campaign.sender_mode,
        allow_fallback=campaign.allow_fallback,
        pause_min_seconds=campaign.pause_min_seconds,
        pause_max_seconds=campaign.pause_max_seconds,
        idle_activity=campaign.idle_activity,
        every_account=campaign.sender_mode == SenderMode.ALL,
    )
    return LoadReport(gap, load.required_seconds, load.busiest_sends, ceil(load.pause_seconds), load.busiest_account_id,
                      ceil(load.wanted_seconds), load.limit_per_hour, load.limit_per_day)  # fmt: skip


async def _owned_accounts(db: AsyncSession, user_id: int, ids: list[int]) -> list[int]:
    ids = list(dict.fromkeys(ids))
    found = set(await db.scalars(select(TgAccount.id).where(TgAccount.id.in_(ids), TgAccount.user_id == user_id)))
    missing = [i for i in ids if i not in found]
    if missing:
        raise CampaignError("Account not found", code="ACCOUNT_NOT_FOUND", kind="not_found", params={"ids": missing})
    return ids


async def _owned_chat_ids(db: AsyncSession, user_id: int, chat_ids: list[int]) -> set[int]:
    """Chats at least one account of the user is linked to (the user's own chat list)."""
    if not chat_ids:
        return set()
    rows = await db.scalars(
        select(AccountChat.chat_id)
        .join(TgAccount, TgAccount.id == AccountChat.account_id)
        .where(AccountChat.chat_id.in_(chat_ids), TgAccount.user_id == user_id)
    )
    return set(rows)


# ---- children ----


async def _set_posts(db: AsyncSession, campaign: Campaign, post_ids: list[int]) -> None:
    ids = list(dict.fromkeys(post_ids))
    posts = {p.id: p for p in await db.scalars(select(Post).where(Post.id.in_(ids), Post.user_id == campaign.user_id))}
    missing = [i for i in ids if i not in posts]
    if missing:
        raise CampaignError("Post not found", code="POST_NOT_FOUND", kind="not_found", params={"ids": missing})
    blocked = [i for i in ids if posts[i].is_blocked]
    if blocked:
        raise CampaignError("Some posts are blocked", code="POST_BLOCKED", params={"ids": blocked})
    existing = {cp.post_id: cp for cp in campaign.posts}
    for post_id, cp in existing.items():
        if post_id not in ids:
            campaign.posts.remove(cp)
    for position, post_id in enumerate(ids):
        if post_id in existing:
            existing[post_id].position = position
        else:
            campaign.posts.append(CampaignPost(post_id=post_id, position=position))
    campaign.posts.sort(key=lambda cp: cp.position)


async def _set_accounts(db: AsyncSession, campaign: Campaign, account_ids: list[int]) -> None:
    ids = await _owned_accounts(db, campaign.user_id, account_ids)
    existing = {ca.account_id: ca for ca in campaign.accounts}
    for account_id, ca in existing.items():
        if account_id not in ids:
            campaign.accounts.remove(ca)
    for account_id in ids:
        if account_id not in existing:
            campaign.accounts.append(CampaignAccount(account_id=account_id))
    # A fixed sender that left the campaign no longer makes sense.
    for target in campaign.targets:
        if target.account_id is not None and target.account_id not in ids:
            target.account_id = None


MAX_COMMENT_RANGE = 10  # posts commented in one run of a channel at most


def _check_comment_range(first: int, last: int) -> None:
    if last < first or last - first + 1 > MAX_COMMENT_RANGE:
        raise _fail("The range of posts is not valid", "COMMENT_RANGE_INVALID", max=MAX_COMMENT_RANGE)


async def _set_targets(db: AsyncSession, campaign: Campaign, targets: list[TargetInput]) -> None:
    by_chat: dict[int, TargetInput] = {}
    for t in targets:
        by_chat[t.chat_id] = t
    owned = await _owned_chat_ids(db, campaign.user_id, list(by_chat))
    missing = [i for i in by_chat if i not in owned]
    if missing:
        raise CampaignError("Chat not found", code="CHAT_NOT_FOUND", kind="not_found", params={"ids": missing})
    campaign_accounts = {ca.account_id for ca in campaign.accounts}
    for t in by_chat.values():
        if t.account_id is not None and t.account_id not in campaign_accounts:
            raise _fail("The fixed sender is not an account of the campaign", "TARGET_ACCOUNT_NOT_IN_CAMPAIGN",
                        chat_id=t.chat_id, account_id=t.account_id)  # fmt: skip
        if t.comment_post_offset is not None and not 1 <= t.comment_post_offset <= 100:
            raise _fail("comment_post_offset must be between 1 and 100", "VALUE_OUT_OF_RANGE",
                        field="comment_post_offset", min=1, max=100)  # fmt: skip
        if t.comment_post_offset_to is not None:
            _check_comment_range(t.comment_post_offset or campaign.comment_post_offset or 1, t.comment_post_offset_to)
    existing = {t.chat_id: t for t in campaign.targets}
    for chat_id, row in existing.items():
        if chat_id not in by_chat:
            campaign.targets.remove(row)
    for chat_id, t in by_chat.items():
        row = existing.get(chat_id)
        if row is None:
            row = CampaignTarget(chat_id=chat_id)
            campaign.targets.append(row)
        row.enabled, row.account_id, row.comment_post_offset = t.enabled, t.account_id, t.comment_post_offset
        row.comment_post_offset_to = t.comment_post_offset_to if t.comment_post_offset is not None else None


async def _check_chat_ids(db: AsyncSession, user_id: int, chat_ids: list[int] | None) -> None:
    if chat_ids:
        owned = await _owned_chat_ids(db, user_id, chat_ids)
        missing = [i for i in chat_ids if i not in owned]
        if missing:
            raise CampaignError("Chat not found", code="CHAT_NOT_FOUND", kind="not_found", params={"ids": missing})


async def _check_ai(db: AsyncSession, campaign: Campaign, values: Mapping[str, Any]) -> None:
    template_id = values["ai_template_id"] if "ai_template_id" in values else campaign.ai_template_id
    if values.get("ai_template_id") is not None:
        template = await db.get(AiTemplate, values["ai_template_id"])
        if template is None or template.user_id != campaign.user_id:
            raise CampaignError("AI template not found", code="TEMPLATE_NOT_FOUND", kind="not_found")
    buffer = values.get("ai_buffer")
    if buffer is not None and not 1 <= buffer <= AI_BUFFER_MAX:
        raise _fail(
            "ai_buffer must be between 1 and 10", "VALUE_OUT_OF_RANGE", field="ai_buffer", min=1, max=AI_BUFFER_MAX
        )
    if values.get("auto_reply_template_id") is not None:
        auto = await db.get(AutoReplyTemplate, values["auto_reply_template_id"])
        if auto is None or auto.user_id != campaign.user_id:
            raise CampaignError("Auto-reply template not found", code="AUTO_REPLY_NOT_FOUND", kind="not_found")
    mode = values.get("ai_mode") or campaign.ai_mode
    if mode != CampaignAiMode.OFF and template_id is None:
        raise CampaignError("Choose an AI template first", code="AI_TEMPLATE_REQUIRED")


# ---- create / update ----


def _normalize(values: Mapping[str, Any]) -> dict[str, Any]:
    unknown = set(values) - FIELDS
    if unknown:
        raise _fail("Unknown campaign fields", "UNKNOWN_FIELDS", fields=sorted(unknown))
    out = dict(values)
    for key, enum_cls in _ENUMS.items():
        if out.get(key) is not None:
            try:
                out[key] = enum_cls(out[key])
            except ValueError as exc:
                raise _fail(f"Invalid value of {key}", "INVALID_VALUE", field=key) from exc
    if "name" in out and out["name"] is not None:
        out["name"] = out["name"].strip()
    if out.get("targets") is not None:
        out["targets"] = [t if isinstance(t, TargetInput) else TargetInput(**t) for t in out["targets"]]
    if out.get("schedule_type") == ScheduleType.INTERVAL:
        out["schedule_type"] = ScheduleType.CONTINUOUS  # the same thing since live sending (ADR-040)
    return out


async def _apply(db: AsyncSession, campaign: Campaign, values: Mapping[str, Any]) -> None:
    _check_scalars(values)
    await _check_chat_ids(db, campaign.user_id, values.get("activity_chat_ids"))
    await _check_ai(db, campaign, values)
    for key, value in values.items():
        if key in _LISTS or (value is None and key not in _NULLABLE):
            continue  # lists are applied below; None for a required field means "not given"
        setattr(campaign, key, value)
    _check_schedule(campaign)
    if campaign.comment_post_offset_to is not None:
        _check_comment_range(campaign.comment_post_offset or 1, campaign.comment_post_offset_to)
    campaign.direct_enabled = campaign.target_mode == TargetMode.DIRECT  # the mode is the one switch (ADR-044)
    if values.get("post_ids") is not None:
        await _set_posts(db, campaign, values["post_ids"])
    if values.get("account_ids") is not None:
        await _set_accounts(db, campaign, values["account_ids"])
    if campaign.direct_enabled:
        await _set_targets(db, campaign, [])  # people, not chats: groups and channels of an earlier mode are dropped
    elif values.get("targets") is not None:
        await _set_targets(db, campaign, values["targets"])


async def create_campaign(db: AsyncSession, user_id: int, name: str, **values: Any) -> Campaign:
    """A new campaign in DRAFT. On a validation error nothing is left in the session (the caller's other work stays)."""
    await check_feature(db, user_id, Restriction.NEW_CAMPAIGNS)
    await require_running(db, user_id)
    normalized = _normalize({"name": name, **values})
    campaign = Campaign(
        user_id=user_id,
        name=normalized["name"],
        status=CampaignStatus.DRAFT,
        target_mode=TargetMode.GROUPS,
        sender_mode=SenderMode.ANY,
        post_rotation=PostRotation.SEQUENTIAL,
        schedule_type=ScheduleType.ONCE,
        timezone="UTC",
        allow_fallback=True,
        comment_post_offset=1,
        skip_already_commented=True,
        pin=False,
        silent=False,
        delete_previous=False,
        idle_activity=False,
        activity_scope=ActivityScope.BOTH,
        activity_reaction_chance=15,
        ai_mode=CampaignAiMode.OFF,
        ai_buffer=2,
        rotation_cursor=0,
    )
    campaign.posts, campaign.accounts, campaign.targets = [], [], []
    async with db.begin_nested():
        db.add(campaign)
        await _apply(db, campaign, normalized)
        await db.flush()
    audit(db, user_id, "campaign.create", "campaign", campaign.id)
    return campaign


async def update_campaign(db: AsyncSession, campaign: Campaign, **values: Any) -> Campaign:
    """Change the given fields. An ACTIVE campaign re-counts its next run when the schedule changed."""
    normalized = _normalize(values)
    async with db.begin_nested():
        await _apply(db, campaign, normalized)
        if _SCHEDULE_FIELDS & set(normalized) and campaign.status == CampaignStatus.ACTIVE:
            campaign.next_run_at = _first_run(campaign, _now(), restart=False)
            if campaign.next_run_at is None:
                raise CampaignError("The schedule has no upcoming run", code="NOTHING_TO_RUN")
        await db.flush()
    return campaign


# ---- lifecycle ----


def _first_run(campaign: Campaign, now: datetime, *, restart: bool) -> datetime | None:
    last = None if restart else campaign.last_run_at
    return next_run(campaign.schedule_type, now, last_run_at=last, **_schedule_kwargs(campaign))


def readiness_problems(campaign: Campaign) -> list[str]:
    """Codes of what is missing before the campaign can start."""
    problems = []
    if campaign.ai_mode == CampaignAiMode.OFF:
        if not campaign.posts:
            problems.append("NO_POSTS")
    elif campaign.ai_template_id is None:
        problems.append("AI_TEMPLATE_REQUIRED")
    if not campaign.accounts:
        problems.append("NO_ACCOUNTS")
    if campaign.target_mode == TargetMode.DIRECT:  # private messages (ADR-044): people instead of chats
        if campaign.recipients_total == 0:
            problems.append("NO_RECIPIENTS")
    elif not any(t.enabled for t in campaign.targets):
        problems.append("NO_TARGETS")
    if campaign.target_mode == TargetMode.DIRECT and campaign.ai_mode != CampaignAiMode.OFF and not campaign.posts:
        problems.append("DIRECT_NEEDS_POSTS")  # private messages use the campaign's own posts, not AI ones
    return problems


async def start_campaign(db: AsyncSession, campaign: Campaign, now: datetime | None = None) -> Campaign:
    """Start a draft / paused / finished campaign. A finished one starts over (a one-time campaign runs again)."""
    now = now or _now()
    if campaign.status == CampaignStatus.ACTIVE:
        raise CampaignError("The campaign is already running", code="CAMPAIGN_ALREADY_ACTIVE", kind="conflict")
    await check_limit(db, campaign.user_id, LimitKind.ACTIVE_CAMPAIGNS)
    problems = readiness_problems(campaign)
    if problems:
        raise CampaignError(
            "The campaign is not ready to start", code="CAMPAIGN_NOT_READY", params={"problems": problems}
        )
    restart = campaign.status in (CampaignStatus.DRAFT, CampaignStatus.FINISHED)
    if campaign.schedule_type != ScheduleType.ONCE and campaign.ends_at is not None and campaign.ends_at <= now:
        # Resuming would send what is left of the round after the end: the end time has to be moved first.
        raise CampaignError("The campaign end time has passed", code="CAMPAIGN_ENDED", kind="conflict")
    if campaign.schedule_type == ScheduleType.ONCE:
        past = campaign.run_at is not None and campaign.run_at < now - RUN_AT_TOLERANCE
        if campaign.run_at is None or (past and campaign.status == CampaignStatus.FINISHED):
            campaign.run_at = now  # no time given, or a finished campaign is run again: at once
        elif past and (restart or campaign.last_run_at is None):
            raise CampaignError("The run time is in the past", code="RUN_AT_IN_PAST")
    try:
        next_at = _first_run(campaign, now, restart=restart)
    except ScheduleError as exc:
        raise CampaignError(str(exc), code="INVALID_SCHEDULE") from exc
    # Resumed after its last run (a one-time campaign paused while sending): its round still has chats to send.
    if next_at is None and (restart or not await _has_dues(db, campaign)):
        raise CampaignError("The schedule has no upcoming run", code="NOTHING_TO_RUN")
    if restart:
        await _clear_dues(db, campaign)  # a fresh start: nothing of an earlier round is left
    campaign.status, campaign.next_run_at = CampaignStatus.ACTIVE, next_at
    if restart:
        campaign.last_run_at = None
    await db.flush()
    return campaign


async def _skip_queued(db: AsyncSession, campaign: Campaign, code: str) -> int:
    """Sends planned by earlier runs but not yet made are skipped, so pausing / stopping really stops."""
    result = await db.execute(
        update(Publication)
        .where(
            Publication.campaign_id == campaign.id,
            Publication.status.in_([PublicationStatus.PENDING, PublicationStatus.RETRY]),
        )
        .values(status=PublicationStatus.SKIPPED, error_code=code)
    )
    return result.rowcount or 0  # type: ignore[attr-defined]


async def _has_dues(db: AsyncSession, campaign: Campaign) -> bool:
    return (await db.scalar(select(CampaignDue.id).where(CampaignDue.campaign_id == campaign.id).limit(1))) is not None


async def _clear_dues(db: AsyncSession, campaign: Campaign) -> None:
    await db.execute(delete(CampaignDue).where(CampaignDue.campaign_id == campaign.id))


async def pause_campaign(db: AsyncSession, campaign: Campaign) -> int:
    """Pause a running campaign; returns the number of queued sends that were skipped. The chats still due in the
    round stay due: resuming goes on with them (ADR-040)."""
    if campaign.status != CampaignStatus.ACTIVE:
        raise CampaignError("Only a running campaign can be paused", code="CAMPAIGN_NOT_ACTIVE", kind="conflict")
    campaign.status = CampaignStatus.PAUSED
    await direct_service.release_queued(db, campaign.id)  # people planned for private messages go back to the pool
    await _return_queued_to_round(db, campaign)
    return await _skip_queued(db, campaign, "CAMPAIGN_PAUSED")


async def hand_over_account_sends(db: AsyncSession, account_id: int, code: str) -> int:
    """An account that cannot write for long (blocked / limited by Telegram): its queued campaign sends are skipped
    and go back into their rounds, so another account of the chat takes them (ADR-040). With sender mode ALL the chat
    stays the account's own: it waits for the account. Returns how many sends were handed over."""
    queued = list(
        await db.scalars(
            select(Publication).where(
                Publication.account_id == account_id,
                Publication.campaign_id.is_not(None),
                Publication.status.in_([PublicationStatus.PENDING, PublicationStatus.RETRY]),
            )
        )
    )
    handed = 0
    for pub in queued:
        campaign = await db.get(Campaign, pub.campaign_id)
        pub.status, pub.error_code = PublicationStatus.SKIPPED, code
        if campaign is None or campaign.sender_mode == SenderMode.ALL:
            continue
        exists_due = await db.scalar(
            select(CampaignDue.id).where(
                CampaignDue.campaign_id == campaign.id,
                CampaignDue.chat_id == pub.chat_id,
                CampaignDue.account_id.is_(None),
            )
        )
        if exists_due is None:
            db.add(CampaignDue(campaign_id=campaign.id, chat_id=pub.chat_id, account_id=None, post_id=pub.post_id,
                               due_since=pub.created_at))  # fmt: skip
            handed += 1
    await db.flush()
    return handed


async def _return_queued_to_round(db: AsyncSession, campaign: Campaign) -> None:
    """Sends handed out but not made go back into the round as due chats, so resuming does not lose them."""
    every = campaign.sender_mode == SenderMode.ALL
    due = {
        (chat_id, account_id)
        for chat_id, account_id in await db.execute(
            select(CampaignDue.chat_id, CampaignDue.account_id).where(CampaignDue.campaign_id == campaign.id)
        )
    }
    queued = await db.scalars(
        select(Publication)
        .where(
            Publication.campaign_id == campaign.id,
            Publication.status.in_([PublicationStatus.PENDING, PublicationStatus.RETRY]),
        )
        .order_by(Publication.created_at)
    )
    for pub in queued:
        key = (pub.chat_id, pub.account_id if every else None)
        if key not in due:
            due.add(key)
            db.add(CampaignDue(campaign_id=campaign.id, chat_id=key[0], account_id=key[1], post_id=pub.post_id,
                               due_since=pub.created_at))  # fmt: skip
    await db.flush()


async def _finish_now(db: AsyncSession, campaign: Campaign, code: str) -> int:
    """Nothing more of the campaign is sent: the round is cleared, queued sends and private messages are skipped."""
    campaign.status, campaign.next_run_at = CampaignStatus.FINISHED, None
    await _clear_dues(db, campaign)
    await direct_service.release_queued(db, campaign.id, RecipientStatus.SKIPPED)
    return await _skip_queued(db, campaign, code)


async def stop_campaign(db: AsyncSession, campaign: Campaign) -> int:
    """Finish a running or paused campaign for good (start again to run it anew)."""
    if campaign.status not in (CampaignStatus.ACTIVE, CampaignStatus.PAUSED):
        raise CampaignError("The campaign is not running", code="CAMPAIGN_NOT_ACTIVE", kind="conflict")
    return await _finish_now(db, campaign, "CAMPAIGN_STOPPED")


async def end_expired_campaigns(db: AsyncSession, now: datetime | None = None) -> list[int]:
    """Running campaigns whose end time has come stop at once (the worker looks every tick): before, the end only
    stopped new runs, and what was already in the round or queued kept being sent for hours. Caller commits.
    Returns the ids of the campaigns ended."""
    now = now or _now()
    ended = []
    for campaign in await db.scalars(
        select(Campaign)
        .where(Campaign.status == CampaignStatus.ACTIVE, Campaign.ends_at.is_not(None), Campaign.ends_at <= now)
        .with_for_update(skip_locked=True)
    ):
        await _finish_now(db, campaign, "CAMPAIGN_ENDED")
        ended.append(campaign.id)
    return ended


async def delete_campaign(db: AsyncSession, campaign: Campaign, actor_user_id: int) -> None:
    """Delete a campaign that is not running. Its publications stay in the history (without the campaign)."""
    if campaign.status == CampaignStatus.ACTIVE:
        raise CampaignError("Stop the campaign before deleting it", code="CAMPAIGN_ACTIVE", kind="conflict")
    await _skip_queued(db, campaign, "CAMPAIGN_DELETED")
    await _clear_dues(db, campaign)
    audit(db, actor_user_id, "campaign.delete", "campaign", campaign.id)
    await db.delete(campaign)
    await db.flush()
