"""Tools of the AI campaign chat (ADR-035). The AI only reads the user's data and calls the same services as the
campaign form, so plan limits, validation and stop words apply as usual. Phones, sessions and proxies never reach it."""

import html
import json
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountChat, AiChat, AiTemplate, Campaign, Chat, Post, TgAccount
from app.models.enums import (
    AccountStatus,
    CampaignAiMode,
    CampaignStatus,
    ChatType,
    ScheduleType,
    SenderMode,
    TargetMode,
)
from app.schemas.campaigns import CampaignCreate, CampaignUpdate
from app.services.errors import ServiceError
from app.services.posting import campaigns as campaign_service
from app.services.posting.posts import create_post

LIST_LIMIT = 300
PREVIEW = 160


class ToolFailure(Exception):
    """A tool call the AI should correct; the text goes back to it as an error result."""


def _dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


# ---- definitions (stable order: they are part of the cached prompt) ----

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_accounts",
        "description": "The user's Telegram accounts that can post: id, name, @username, status, Premium, country of "
        "the number and how many groups each is in. Use the ids in save_campaign.",
        "input_schema": {
            "type": "object",
            "properties": {
                "only_active": {"type": "boolean", "description": "Only accounts that work now (default true)."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "find_chats",
        "description": "Groups and channels (with comments) where the user's accounts are members and can write. "
        "Search by words in the title or @username; several keywords match any of them. Returns chat ids for "
        "save_campaign, members count and how many accounts can write there. The service cannot join new "
        "chats from here: for new groups the user goes to the Joining page.",
        "input_schema": {
            "type": "object",
            "properties": {
                "keywords": {"type": "array", "items": {"type": "string"}, "description": "Words to look for."},
                "kind": {"type": "string", "enum": ["groups", "channels", "any"], "description": "Default any."},
                "account_ids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "Only chats of these accounts (default: all active accounts).",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_posts",
        "description": "The user's saved posts (id, title, start of the text, media, Premium emoji).",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Words in the title or text."}},
            "additionalProperties": False,
        },
    },
    {
        "name": "list_ai_templates",
        "description": "The user's AI post templates (id, name, task). A campaign with ai_mode 'approval' or 'auto' "
        "writes a new post from its template for every run.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "create_post",
        "description": "Saves a new post with the exact text the user gave or approved (plain text, line breaks kept). "
        "Returns its id for save_campaign. Never invent post text without the user's approval.",
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short name for the list of posts."},
                "text": {"type": "string"},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "save_campaign",
        "description": "Creates a campaign as a DRAFT (without campaign_id) or changes a draft / paused campaign of "
        "this chat (with campaign_id; lists are replaced as a whole). Nothing is sent until it is started. "
        "Returns a summary with what is still missing, or an error to fix.",
        "input_schema": {
            "type": "object",
            "properties": {
                "campaign_id": {"type": "integer"},
                "name": {"type": "string"},
                "target_mode": {
                    "type": "string",
                    "enum": [
                        m.value for m in TargetMode if m != TargetMode.DIRECT
                    ],  # the lists of people are pasted in the panel
                    "description": "groups = messages in groups; channels = comments under channel posts; mixed.",
                },
                "sender_mode": {
                    "type": "string",
                    "enum": [SenderMode.ANY.value, SenderMode.ROUND_ROBIN.value, SenderMode.ALL.value],
                    "description": "any = the first free account in the chat; round_robin = take turns; all = every "
                    "account in the chat writes there (default any).",
                },
                "account_ids": {"type": "array", "items": {"type": "integer"}},
                "chat_ids": {"type": "array", "items": {"type": "integer"}, "description": "Targets from find_chats."},
                "post_ids": {"type": "array", "items": {"type": "integer"}},
                "ai_mode": {
                    "type": "string",
                    "enum": [m.value for m in CampaignAiMode],
                    "description": "off = use post_ids; approval = AI posts wait for the user; auto = AI posts go out.",
                },
                "ai_template_id": {"type": "integer"},
                "schedule_type": {
                    "type": "string",
                    "enum": [ScheduleType.ONCE.value, ScheduleType.CONTINUOUS.value, ScheduleType.CRON.value],
                },
                "run_at": {"type": "string", "description": "once: ISO date-time with offset; omit = at start."},
                "interval_minutes": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "continuous: a group gets a post at most once per this many minutes.",
                },
                "cron": {"type": "string", "description": "cron: e.g. '0 9,18 * * 1-5' in the time zone."},
                "timezone": {"type": "string", "description": "IANA name; default the user's."},
                "starts_at": {"type": "string", "description": "ISO date-time: no runs before."},
                "ends_at": {"type": "string", "description": "ISO date-time: no runs after."},
                "pause_min_seconds": {"type": "integer", "minimum": 0},
                "pause_max_seconds": {"type": "integer", "minimum": 0},
                "idle_activity": {"type": "boolean", "description": "Accounts read and react between sends."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "request_start",
        "description": "Asks the user to confirm starting a saved campaign: the panel shows a confirmation with "
        "buttons. After calling it, ask 'Are you sure?' in the user's language and stop; start only on the "
        "user's next message if it clearly confirms.",
        "input_schema": {
            "type": "object",
            "properties": {"campaign_id": {"type": "integer"}},
            "required": ["campaign_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "start_campaign",
        "description": "Starts a campaign the user has just confirmed (after request_start, in a later message). "
        "Sending begins by the schedule.",
        "input_schema": {
            "type": "object",
            "properties": {"campaign_id": {"type": "integer"}},
            "required": ["campaign_id"],
            "additionalProperties": False,
        },
    },
]


# ---- inputs ----


class FindChatsIn(BaseModel):
    keywords: list[str] = Field(default_factory=list, max_length=20)
    kind: str = "any"
    account_ids: list[int] | None = None
    limit: int = Field(default=60, ge=1, le=200)


class CreatePostIn(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    text: str = Field(min_length=1, max_length=4096)


class SaveCampaignIn(BaseModel):
    campaign_id: int | None = None
    name: str | None = None
    target_mode: TargetMode | None = None
    sender_mode: SenderMode | None = None
    account_ids: list[int] | None = None
    chat_ids: list[int] | None = None
    post_ids: list[int] | None = None
    ai_mode: CampaignAiMode | None = None
    ai_template_id: int | None = None
    schedule_type: ScheduleType | None = None
    run_at: str | None = None
    interval_minutes: int | None = Field(default=None, ge=1)
    cron: str | None = None
    timezone: str | None = None
    starts_at: str | None = None
    ends_at: str | None = None
    pause_min_seconds: int | None = Field(default=None, ge=0)
    pause_max_seconds: int | None = Field(default=None, ge=0)
    idle_activity: bool | None = None


class CampaignIdIn(BaseModel):
    campaign_id: int


@dataclass
class ToolContext:
    db: AsyncSession
    user_id: int
    timezone: str
    chat: AiChat
    events: list[dict[str, Any]] = field(default_factory=list)  # what the panel shows as cards


# ---- implementations ----


async def _accounts(ctx: ToolContext, args: dict[str, Any]) -> Any:
    only_active = args.get("only_active", True)
    in_groups = (
        select(func.count())
        .where(AccountChat.account_id == TgAccount.id, AccountChat.is_member.is_(True))
        .scalar_subquery()
    )
    query = select(TgAccount, in_groups).where(TgAccount.user_id == ctx.user_id).order_by(TgAccount.id)
    if only_active:
        query = query.where(TgAccount.status == AccountStatus.ACTIVE)
    rows = (await ctx.db.execute(query.limit(LIST_LIMIT))).all()
    return [
        {
            "id": a.id,
            "name": " ".join(p for p in (a.first_name,) if p) or None,
            "username": a.username,
            "status": a.status.value,
            "premium": a.is_premium,
            "country": a.phone_country,
            "groups": count,
        }
        for a, count in rows
    ]


async def _find_chats(ctx: ToolContext, args: dict[str, Any]) -> Any:
    data = FindChatsIn.model_validate(args)
    accounts = select(TgAccount.id).where(TgAccount.user_id == ctx.user_id, TgAccount.status == AccountStatus.ACTIVE)
    if data.account_ids:
        accounts = accounts.where(TgAccount.id.in_(data.account_ids))
    writable = case(
        (
            (AccountChat.is_excluded.is_(False))
            & ((Chat.type == ChatType.CHANNEL) | (AccountChat.rights["send_text"].as_boolean().is_(True))),
            1,
        ),
        else_=0,
    )
    query = (
        select(Chat, func.count(AccountChat.id), func.coalesce(func.sum(writable), 0))
        .join(AccountChat, AccountChat.chat_id == Chat.id)
        .where(AccountChat.account_id.in_(accounts), AccountChat.is_member.is_(True))
        .group_by(Chat.id)
        .having(func.coalesce(func.sum(writable), 0) > 0)
        .order_by(func.coalesce(Chat.members_count, 0).desc(), Chat.id)
        .limit(data.limit)
    )
    if data.kind == "groups":
        query = query.where(Chat.type != ChatType.CHANNEL)
    elif data.kind == "channels":
        query = query.where(Chat.type == ChatType.CHANNEL, Chat.linked_chat_id.is_not(None))
    else:
        query = query.where(or_(Chat.type != ChatType.CHANNEL, Chat.linked_chat_id.is_not(None)))
    words = [w.strip().lower() for w in data.keywords if w.strip()]
    if words:
        query = query.where(
            or_(
                *(
                    or_(
                        func.lower(Chat.title).contains(w, autoescape=True),
                        func.lower(func.coalesce(Chat.username, "")).contains(w, autoescape=True),
                    )
                    for w in words
                )
            )
        )
    rows = (await ctx.db.execute(query)).all()
    return [
        {
            "id": c.id,
            "title": c.title,
            "username": c.username,
            "type": "channel_comments" if c.type == ChatType.CHANNEL else "group",
            "members": c.members_count,
            "accounts_can_write": int(usable),
        }
        for c, _, usable in rows
    ]


async def _posts(ctx: ToolContext, args: dict[str, Any]) -> Any:
    query = select(Post).where(Post.user_id == ctx.user_id).order_by(Post.id.desc()).limit(100)
    words = (args.get("query") or "").strip().lower()
    if words:
        query = query.where(
            or_(
                func.lower(func.coalesce(Post.title, "")).contains(words, autoescape=True),
                func.lower(Post.text).contains(words, autoescape=True),
            )
        )
    return [
        {
            "id": p.id,
            "title": p.title,
            "text": (p.text or "")[:PREVIEW],
            "media": len(p.media or []),
            "premium_emoji": p.has_premium_content,
        }
        for p in await ctx.db.scalars(query)
    ]


async def _templates(ctx: ToolContext, args: dict[str, Any]) -> Any:
    query = select(AiTemplate).where(AiTemplate.user_id == ctx.user_id).order_by(AiTemplate.id.desc()).limit(100)
    return [{"id": t.id, "name": t.name, "task": (t.task or "")[:PREVIEW]} for t in await ctx.db.scalars(query)]


async def _create_post(ctx: ToolContext, args: dict[str, Any]) -> Any:
    data = CreatePostIn.model_validate(args)
    post = await create_post(ctx.db, ctx.user_id, html.escape(data.text, quote=False), title=data.title)
    return {"post_id": post.id}


def _campaign_values(data: SaveCampaignIn, creating: bool, timezone: str) -> dict[str, Any]:
    values = data.model_dump(exclude_unset=True, exclude={"campaign_id", "chat_ids", "interval_minutes"})
    if data.chat_ids is not None:
        values["targets"] = [{"chat_id": chat_id} for chat_id in data.chat_ids]
    if data.interval_minutes is not None:
        values["interval_seconds"] = data.interval_minutes * 60
    if creating:
        values.setdefault("timezone", timezone)
    model = (CampaignCreate if creating else CampaignUpdate).model_validate(values)
    changes = {k: getattr(model, k) for k in model.model_fields_set}
    if changes.get("targets") is not None:
        changes["targets"] = [t.model_dump() for t in model.targets or []]
    return changes


async def _owned_campaign(ctx: ToolContext, campaign_id: int) -> Campaign:
    campaign = await ctx.db.get(Campaign, campaign_id)
    if campaign is None or campaign.user_id != ctx.user_id:
        raise ToolFailure(f"Campaign {campaign_id} not found")
    return campaign


def summary(campaign: Campaign) -> dict[str, Any]:
    return {
        "campaign_id": campaign.id,
        "name": campaign.name,
        "status": campaign.status.value,
        "target_mode": campaign.target_mode.value,
        "accounts": len(campaign.accounts),
        "targets": len([t for t in campaign.targets if t.enabled]),
        "posts": len(campaign.posts),
        "ai_mode": campaign.ai_mode.value,
        "schedule": {
            "type": campaign.schedule_type.value,
            "run_at": campaign.run_at,
            "interval_minutes": campaign.interval_seconds // 60 if campaign.interval_seconds else None,
            "cron": campaign.cron,
            "timezone": campaign.timezone,
            "starts_at": campaign.starts_at,
            "ends_at": campaign.ends_at,
        },
        "missing_to_start": campaign_service.readiness_problems(campaign),
    }


async def _save_campaign(ctx: ToolContext, args: dict[str, Any]) -> Any:
    data = SaveCampaignIn.model_validate(args)
    if data.campaign_id is None:
        if not data.name:
            raise ToolFailure("A new campaign needs a name")
        values = _campaign_values(data, True, ctx.timezone)
        campaign = await campaign_service.create_campaign(ctx.db, ctx.user_id, values.pop("name"), **values)
    else:
        campaign = await _owned_campaign(ctx, data.campaign_id)
        if campaign.status == CampaignStatus.ACTIVE:
            raise ToolFailure("The campaign is running: change it in the campaign form, or pause it first")
        await campaign_service.update_campaign(ctx.db, campaign, **_campaign_values(data, False, ctx.timezone))
    await ctx.db.refresh(campaign)
    if campaign.id not in ctx.chat.campaign_ids:
        ctx.chat.campaign_ids = [*ctx.chat.campaign_ids, campaign.id]
    ctx.events.append({"kind": "campaign", "campaign_id": campaign.id})
    return summary(campaign)


async def _request_start(ctx: ToolContext, args: dict[str, Any]) -> Any:
    campaign = await _owned_campaign(ctx, CampaignIdIn.model_validate(args).campaign_id)
    problems = campaign_service.readiness_problems(campaign)
    if problems:
        raise ToolFailure(f"Not ready to start, missing: {', '.join(problems)}")
    ctx.chat.pending_start_campaign_id = campaign.id
    ctx.chat.pending_start_turn = ctx.chat.turns
    ctx.events.append({"kind": "confirm_start", "campaign_id": campaign.id})
    return {"asked": True, "next": "Ask the user to confirm in their language and wait for the answer."}


async def _start(ctx: ToolContext, args: dict[str, Any]) -> Any:
    campaign = await _owned_campaign(ctx, CampaignIdIn.model_validate(args).campaign_id)
    chat = ctx.chat
    confirmed = (
        chat.pending_start_campaign_id == campaign.id
        and chat.pending_start_turn is not None
        and chat.pending_start_turn < chat.turns
    )
    if not confirmed:
        raise ToolFailure("Not confirmed: call request_start, ask the user and wait for their next message")
    await campaign_service.start_campaign(ctx.db, campaign)
    chat.pending_start_campaign_id = chat.pending_start_turn = None
    ctx.events.append({"kind": "started", "campaign_id": campaign.id})
    return {"started": True, "status": campaign.status.value, "next_run_at": campaign.next_run_at}


HANDLERS = {
    "list_accounts": _accounts,
    "find_chats": _find_chats,
    "list_posts": _posts,
    "list_ai_templates": _templates,
    "create_post": _create_post,
    "save_campaign": _save_campaign,
    "request_start": _request_start,
    "start_campaign": _start,
}


async def run_tool(ctx: ToolContext, name: str, args: Any) -> tuple[str, bool]:
    """The tool's answer for the AI and whether it is an error. Writes run in a savepoint: a refused change leaves
    nothing behind."""
    handler = HANDLERS.get(name)
    if handler is None:
        return f"Unknown tool {name}", True
    if not isinstance(args, dict):
        return "The input must be an object", True
    try:
        async with ctx.db.begin_nested():
            result = await handler(ctx, args)
    except ToolFailure as exc:
        return str(exc), True
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:8])
        return f"Invalid input: {problems}", True
    except ServiceError as exc:
        return _dump({"error": exc.code, "message": str(exc), "params": getattr(exc, "params", None)}), True
    return _dump(result), False
