"""Support conversations (ADR-052): one per visitor, answered by the AI until the visitor asks for a person; then the
messages go to the owner's bot chat and the AI is silent until the owner closes live support."""

import hashlib
import logging
import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import anthropic
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Plan, SupportChat, SupportMessage, User
from app.models.enums import UserRole
from app.services.ai.generator import AiError
from app.services.billing.plans import TRIAL_PLAN_CODE, Term, list_plans, plan_terms
from app.services.billing.subscription import get_entitlement
from app.services.support.bot import SupportBot
from app.services.support.knowledge import load as load_knowledge

log = logging.getLogger("support")

USER, AI, ADMIN, SYSTEM = "user", "ai", "admin", "system"
# System messages are codes the widget translates.
LIVE_ON, LIVE_OFF, AI_LIMIT, AI_ERROR = "live_on", "live_off", "ai_limit", "ai_error"

MAX_TOKENS = 800
HISTORY_MESSAGES = 16  # user and AI messages the AI sees
OWNER_CONTEXT_MESSAGES = 8  # recent messages shown to the owner when live support starts

# A short message naming a person / live support switches to live support (uk / ru / en).
_LIVE_WORDS = re.compile(
    r"жив\w*\s+(підтримк|поддержк)|live\s*(support|chat|agent)|оператор|operator|людин|человек|\bhuman\b|адмін|админ",
    re.IGNORECASE,
)
LIVE_MESSAGE_MAX = 60

SYSTEM_PROMPT = """You are the support assistant on the website of Telebot (telebot.my): a service that manages a \
person's Telegram accounts as one system (accounts and backup sessions, groups and folders, AI group search, posts and \
campaigns, private messages, auto-replies, "live" accounts, Telegram Premium purchase, analytics). You talk to a \
visitor in the support chat at the bottom right of the site.

Answer questions about the service, the site and how to use it, using only <knowledge>, <plans> and <visitor> below.

Rules:
- Reply in the language the visitor's last message is written in (Ukrainian, Russian or English), even when the \
interface language differs; only when that is unclear, in the interface language from <visitor>.
- Be brief: 1-5 sentences or a short list with "-". Plain text: no Markdown headings, tables or bold.
- Name menu sections exactly as the visitor sees them: `nav.*` in Ukrainian, `nav_en.*` in English, `nav_ru.*` in \
Russian (the interface language is in <visitor>).
- Never invent prices, limits, features, dates or promises. Prices and plan limits come only from <plans>.
- If the answer is not in the knowledge, or the question is about a specific payment or refund, an error or bug, \
the visitor's own account or campaign, cooperation, or the visitor is unhappy: do not guess. Say that a person from \
support will help and tell the visitor to write "Жива підтримка" (in Russian "Живая поддержка", in English "Live \
support") or press the button with these words in this chat.
- You cannot see or change anything in the visitor's account; explain where in the panel it is done.
- Never ask for passwords, login codes, .session files or card details. Do not add warnings about them to your \
answers; warn only when the visitor's own message contains or offers such data. Mentioning that an account is \
connected with a .session file is not offering one.
- Questions not about the service: decline politely in one sentence."""


def guest_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def wants_live(text: str) -> bool:
    text = text.strip()
    return len(text) <= LIVE_MESSAGE_MAX and bool(_LIVE_WORDS.search(text))


def _now() -> datetime:
    return datetime.now(UTC)


async def find_chat(db: AsyncSession, user_id: int | None, key_hash: str | None) -> SupportChat | None:
    """The visitor's conversation. A guest who logs in keeps the conversation they had as a guest, unless the user
    already has one."""
    if user_id is not None:
        chat = await db.scalar(select(SupportChat).where(SupportChat.user_id == user_id))
        if chat is None and key_hash:
            chat = await db.scalar(
                select(SupportChat).where(SupportChat.guest_key_hash == key_hash, SupportChat.user_id.is_(None))
            )
            if chat is not None:
                chat.user_id, chat.guest_key_hash = user_id, None
        return chat
    if key_hash:
        return await db.scalar(select(SupportChat).where(SupportChat.guest_key_hash == key_hash))
    return None


async def messages_of(db: AsyncSession, chat_id: int, after_id: int = 0, limit: int = 200) -> list[SupportMessage]:
    rows = await db.scalars(
        select(SupportMessage)
        .where(SupportMessage.chat_id == chat_id, SupportMessage.id > after_id)
        .order_by(SupportMessage.id.desc())
        .limit(limit)
    )
    return list(reversed(list(rows)))


async def add_message(
    db: AsyncSession,
    chat: SupportChat,
    sender: str,
    text: str,
    *,
    author_id: int | None = None,
    tg_message_id: int | None = None,
) -> SupportMessage:
    message = SupportMessage(
        chat_id=chat.id, sender=sender, text=text, author_id=author_id, tg_message_id=tg_message_id, created_at=_now()
    )
    db.add(message)
    chat.last_message_at = message.created_at
    if sender == ADMIN or (sender == SYSTEM and text == LIVE_OFF):
        chat.unread_user += 1
    await db.flush()
    return message


async def describe_visitor(db: AsyncSession, chat: SupportChat) -> str:
    """One line about the visitor for the owner and the AI: e-mail, plan and its state, or "guest"."""
    if chat.user_id is None:
        return f"гість, мова {chat.language}"
    user = await db.get(User, chat.user_id)
    if user is None:
        return f"користувач {chat.user_id}"
    ent = await get_entitlement(db, user.id)
    until = f" до {ent.active_until:%Y-%m-%d}" if ent.active_until else ""
    name = user.email or (f"@{user.username}" if user.username else f"Telegram {user.tg_user_id}")
    return f"{name} (id {user.id}, тариф {ent.plan.name}, {ent.state.value}{until}), мова {chat.language}"


def _quote(message: SupportMessage) -> str:
    who = {USER: "👤", AI: "🤖", ADMIN: "🛟"}.get(message.sender)
    if who is None:
        return ""
    text = message.text if len(message.text) <= 400 else message.text[:400] + "…"
    return f"{who} {text}"


async def go_live(db: AsyncSession, chat: SupportChat, bot: SupportBot | None) -> SupportMessage | None:
    """Switches the conversation to live support and tells the owner, with the recent messages for context.
    `None` when it is live already."""
    if chat.live:
        return None
    chat.live, chat.live_since = True, _now()
    chat.unread_admin += 1
    recent = [q for q in map(_quote, await messages_of(db, chat.id, limit=OWNER_CONTEXT_MESSAGES)) if q]
    lines = [
        f"🆘 Підтримка #{chat.id}: просять живу підтримку",
        await describe_visitor(db, chat),
        f"Сторінка: {chat.page or '—'}",
    ]
    if recent:
        lines += ["", "Останні повідомлення:", *recent]
    lines += ["", "Відповідайте реплаєм на це або наступні повідомлення; /close реплаєм — завершити."]
    tg_id = await bot.send("\n".join(lines)) if bot else None
    return await add_message(db, chat, SYSTEM, LIVE_ON, tg_message_id=tg_id)


async def forward_to_owner(
    db: AsyncSession, chat: SupportChat, message: SupportMessage, bot: SupportBot | None
) -> None:
    """A visitor's message during live support: to the owner's bot chat (replies to it reach the visitor)."""
    chat.unread_admin += 1
    if bot is None:
        return
    who = "гість" if chat.user_id is None else (await describe_visitor(db, chat)).split(" (")[0]
    message.tg_message_id = await bot.send(f"💬 #{chat.id} {who}:\n{message.text}")


async def close_live(db: AsyncSession, chat: SupportChat, author_id: int | None) -> SupportMessage | None:
    if not chat.live:
        return None
    chat.live, chat.live_since, chat.unread_admin = False, None, 0
    return await add_message(db, chat, SYSTEM, LIVE_OFF, author_id=author_id)


async def admin_reply(
    db: AsyncSession, chat: SupportChat, text: str, author_id: int | None, tg_message_id: int | None = None
) -> SupportMessage:
    chat.unread_admin = 0
    return await add_message(db, chat, ADMIN, text, author_id=author_id, tg_message_id=tg_message_id)


# ---- the AI ----


def _plans_text(plans: list[Plan], terms: dict[int, list[Term]] | None = None) -> str:
    def limit(value: int | None) -> str:
        return "unlimited" if value is None else str(value)

    lines = []
    for p in plans:
        price = "free" if Decimal(p.price_usdt) == 0 else f"{p.price_usdt} USD"
        others = [t for t in (terms or {}).get(p.id, []) if t.days != p.period_days]
        limits = {
            "accounts": p.max_accounts,
            "chats per account": p.max_chats_per_account,
            "publications a day": p.max_publications_per_day,
            "AI generations per 30 days": p.max_ai_generations,
            "active campaigns": p.max_active_campaigns,
            "private messages a day": p.max_direct_per_day,
            "group searches a day": p.max_searches_per_day,
        }
        described = ", ".join(f"{name} {limit(value)}" for name, value in limits.items())
        catalog = "yes" if p.catalog else "no"
        lines.append(
            f"- {p.name} ({p.code}): {price} / {p.period_days} days"
            + "".join(f", {t.price_usdt} USD / {t.days} days" for t in others)
            + f"; {described}, "
            f"analytics {p.analytics}, catalog {catalog}"
        )
    settings = get_settings()
    trial = settings.billing_trial_days
    if trial:
        lines.append(
            f"- Free trial: {trial} days right after registration, with the limits of the {TRIAL_PLAN_CODE} plan"
        )
    lines.append(f"- After a subscription ends everything keeps working for {settings.billing_grace_days} more days")
    return "\n".join(lines)


def _history(messages: list[SupportMessage]) -> list[dict[str, Any]]:
    """User and AI messages as the Messages API wants them: alternating roles, from a user message to a user message.
    The owner's answers stay out (the AI must not speak for the owner)."""
    turns: list[dict[str, Any]] = []
    for m in messages:
        if m.sender not in (USER, AI):
            continue
        role = "user" if m.sender == USER else "assistant"
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"] += "\n\n" + m.text
        else:
            turns.append({"role": role, "content": m.text})
    turns = turns[-HISTORY_MESSAGES:]
    while turns and turns[0]["role"] != "user":
        turns.pop(0)
    return turns


def model_name() -> str:
    return get_settings().ai_model


async def ai_answer(client: anthropic.AsyncAnthropic, db: AsyncSession, chat: SupportChat) -> str:
    """The AI's answer to the visitor's latest message; tokens are added to the conversation. Raises `AiError`."""
    history = _history(await messages_of(db, chat.id, limit=HISTORY_MESSAGES * 2))
    if not history or history[-1]["role"] != "user":
        raise AiError("AI_BAD_REQUEST", "Nothing to answer")
    visitor = await describe_visitor(db, chat)
    plans = await list_plans(db)
    context = (
        f"<visitor>{visitor}; interface language: {chat.language}; page: {chat.page or '-'}; "
        f"logged in: {'yes' if chat.user_id else 'no'}</visitor>\n"
        f"<plans>\n{_plans_text(plans, {p.id: await plan_terms(db, p) for p in plans})}\n</plans>\n"
        "The knowledge is in Ukrainian, but answer in the language of the visitor's last message: English to English, "
        "Russian to Russian, Ukrainian to Ukrainian."
    )
    try:
        response = await client.messages.create(
            model=model_name(),
            max_tokens=MAX_TOKENS,
            system=[
                {
                    "type": "text",
                    "text": f"{SYSTEM_PROMPT}\n\n<knowledge>\n{load_knowledge()}</knowledge>",
                    "cache_control": {"type": "ephemeral"},
                },
                {"type": "text", "text": context},
            ],
            messages=history,
        )
    except anthropic.AuthenticationError as exc:
        raise AiError("AI_AUTH", "Invalid Anthropic API key") from exc
    except anthropic.RateLimitError as exc:
        raise AiError("AI_RATE_LIMIT", "AI rate limit reached") from exc
    except anthropic.APIStatusError as exc:
        raise AiError("AI_UNAVAILABLE", f"AI service error ({exc.status_code})") from exc
    except anthropic.APIConnectionError as exc:
        raise AiError("AI_UNAVAILABLE", "Cannot reach AI service") from exc
    usage = response.usage
    chat.ai_input_tokens += (
        usage.input_tokens + (usage.cache_read_input_tokens or 0) + (usage.cache_creation_input_tokens or 0)
    )
    chat.ai_output_tokens += usage.output_tokens
    text = "".join(b.text for b in response.content if getattr(b, "type", None) == "text")
    text = text.replace("**", "").strip()  # the widget shows plain text; the AI sometimes still marks bold
    if response.stop_reason == "refusal" or not text:
        raise AiError("AI_REFUSED", "AI gave no answer")
    return text


# ---- the owner's replies from the bot chat ----


async def _owner_id(db: AsyncSession) -> int | None:
    return await db.scalar(select(User.id).where(User.role == UserRole.OWNER).order_by(User.id).limit(1))


async def handle_update(db: AsyncSession, update: dict[str, Any], bot: SupportBot, chat_id: str) -> str:
    """One `getUpdates` item from the bot chat. Returns what happened (for the log and tests): `ignored`,
    `hint`, `unknown`, `not_text`, `closed`, `replied`. Messages from other chats are ignored."""
    message = update.get("message") or {}
    if str((message.get("chat") or {}).get("id")) != str(chat_id):
        return "ignored"
    text = (message.get("text") or "").strip()
    reply_to = (message.get("reply_to_message") or {}).get("message_id")
    own_id = message.get("message_id")
    if not reply_to:
        if text.startswith("/start"):
            return "ignored"
        await bot.send("Щоб відповісти користувачу, зробіть реплай на його повідомлення.", reply_to=own_id)
        return "hint"
    target = await db.scalar(select(SupportMessage).where(SupportMessage.tg_message_id == reply_to).limit(1))
    chat = await db.get(SupportChat, target.chat_id) if target else None
    if chat is None:
        await bot.send("Не знайшов розмову підтримки для цього повідомлення.", reply_to=own_id)
        return "unknown"
    if not text:
        await bot.send("Поки що передаю користувачу лише текст.", reply_to=own_id)
        return "not_text"
    owner = await _owner_id(db)
    if text.lower() in ("/close", "/закрити"):
        closed = await close_live(db, chat, owner)
        await db.commit()
        await bot.send(f"#{chat.id}: жива підтримка завершена." if closed else f"#{chat.id} вже не в живій підтримці.")
        return "closed"
    await admin_reply(db, chat, text[: get_settings().support_message_max], owner, tg_message_id=own_id)
    await db.commit()
    if own_id:
        await bot.react(own_id)
    return "replied"
