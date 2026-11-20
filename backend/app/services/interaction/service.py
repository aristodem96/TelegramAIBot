"""Account interaction (ADR-020): groups, personas and one dialog step between two accounts."""

import asyncio
import contextlib
import hashlib
import json
import logging
import random
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import anthropic
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon import errors as tg_errors
from telethon.tl.types import InputPeerUser

from app.core.config import get_settings
from app.models import (
    AccountChat,
    Chat,
    InteractionGroup,
    InteractionMember,
    InteractionMessage,
    InteractionPair,
    TgAccount,
)
from app.models.enums import (
    AccountStatus,
    ActivityScope,
    InteractionGroupStatus,
    InteractionIntensity,
    InteractionMemberStatus,
    InteractionPairStatus,
)
from app.services.ai.generator import AiError, record_usage
from app.services.errors import ServiceError
from app.services.interaction.ai import compose_line, generate_persona, pick_browse_chats, pick_topic
from app.services.interaction.messaging import (
    DialogView,
    PeerNotFound,
    Sleep,
    find_partner,
    mark_read,
    react,
    read_dialog,
    send_typed,
)
from app.services.settings import account_limits
from app.services.telegram.activity import STOP_ERRORS, ActivityOptions, ActivityRunner, ActivityStats
from app.services.telegram.reactions import ReactionLimiter, can_react_to, choose_reaction

log = logging.getLogger(__name__)


class InteractionError(ServiceError):
    """Interaction errors; `code` is what the panel translates."""

    code = "INTERACTION_ERROR"


def _now() -> datetime:
    return datetime.now(UTC)


def lang_code(account: TgAccount) -> str | None:
    """Language of the account's client (from the session's .json), e.g. "es"."""
    code = (account.device or {}).get("lang_code")
    return code.split("-")[0].lower() if isinstance(code, str) and code else None


# ---- groups ----

_LANGUAGE = re.compile(r"^[a-z]{2,3}$")


def normalize_language(value: str | None) -> str | None:
    """ISO 639-1 code for a group (e.g. "uk", "es-ES" -> "es"); empty / "account" -> None (accounts' own language)."""
    if value is None or value.strip().lower() in ("", "account", "default"):
        return None
    code = value.strip().lower().replace("_", "-").split("-")[0]
    if not _LANGUAGE.match(code):
        raise InteractionError(f"Invalid language code: {value!r}", code="INVALID_LANGUAGE")
    return code


async def set_group_language(db: AsyncSession, group: InteractionGroup, value: str | None) -> None:
    group.language = normalize_language(value)


async def create_group(
    db: AsyncSession,
    user_id: int,
    name: str,
    account_ids: list[int],
    *,
    intensity: InteractionIntensity = InteractionIntensity.MEDIUM,
    language: str | None = None,
) -> InteractionGroup:
    ids = list(dict.fromkeys(account_ids))
    accounts = list(await db.scalars(select(TgAccount).where(TgAccount.id.in_(ids), TgAccount.user_id == user_id)))
    if len(accounts) != len(ids):
        raise InteractionError(
            "Some accounts do not exist or belong to another user", code="NOT_FOUND", kind="not_found"
        )
    group = InteractionGroup(
        user_id=user_id, name=name.strip()[:255] or "Group", intensity=intensity, language=normalize_language(language)
    )
    db.add(group)
    await db.flush()
    for account_id in ids:
        db.add(InteractionMember(group_id=group.id, account_id=account_id))
    await db.flush()
    await db.refresh(group, ["members"])
    return group


def _check_zone(name: str) -> str:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise InteractionError(
            f"Unknown time zone {name!r}", code="INVALID_TIMEZONE", params={"timezone": name}
        ) from exc
    return name


def _check_hour(value: int) -> int:
    if not 0 <= value <= 23:
        raise InteractionError("Hour must be 0-23", code="VALUE_OUT_OF_RANGE", params={"min": 0, "max": 23})
    return value


_UNSET: Any = object()


async def configure_group(
    group: InteractionGroup,
    *,
    name: str | None = None,
    intensity: InteractionIntensity | None = None,
    active_from_hour: int | None = None,
    active_to_hour: int | None = None,
    timezone: str | None = None,
    language: str | None = _UNSET,
    ends_at: datetime | None = _UNSET,
    browse_enabled: bool | None = None,
    browse_scope: str | None = None,
    browse_reaction_chance: int | None = _UNSET,
) -> None:
    """Change the settings of a group; only the given arguments change (`language=None` and `ends_at=None` are values:
    "each account its own language" and "until stopped"). A running group picks them up on the next step."""
    if name is not None:
        if not name.strip():
            raise InteractionError("The name is empty", code="GROUP_NAME_REQUIRED")
        group.name = name.strip()[:255]
    if intensity is not None:
        group.intensity = intensity
    if active_from_hour is not None:
        group.active_from_hour = _check_hour(active_from_hour)
    if active_to_hour is not None:
        group.active_to_hour = _check_hour(active_to_hour)
    if timezone is not None:
        group.timezone = _check_zone(timezone)
    if language is not _UNSET:
        group.language = normalize_language(language)
    if ends_at is not _UNSET:
        if ends_at is not None and ends_at.tzinfo is None:
            raise InteractionError("The end time needs a time zone", code="NAIVE_DATETIME")
        group.ends_at = ends_at
    if browse_enabled is not None:
        group.browse_enabled = browse_enabled
    if browse_scope is not None:
        if browse_scope not in (ActivityScope.CHANNELS, ActivityScope.GROUPS, ActivityScope.BOTH):
            raise InteractionError(f"Unknown browse scope {browse_scope!r}", code="INVALID_BROWSE_SCOPE")
        group.browse_scope = ActivityScope(browse_scope)
    if browse_reaction_chance is not _UNSET:
        if browse_reaction_chance is not None and not 0 <= browse_reaction_chance <= 100:
            raise InteractionError("Chance must be 0-100", code="VALUE_OUT_OF_RANGE", params={"min": 0, "max": 100})
        group.browse_reaction_chance = browse_reaction_chance


async def delete_group(db: AsyncSession, group: InteractionGroup) -> None:
    """Delete a group with its members, dialogs and journal. A running group must be stopped or paused first."""
    if group.status == InteractionGroupStatus.ACTIVE:
        raise InteractionError("Stop the group first", code="GROUP_ACTIVE", kind="conflict")
    await db.delete(group)


PERSONA_LENGTHS = ("very short", "short", "medium")
PERSONA_EMOJI = ("never", "rarely", "often")
PERSONA_TEXT_MAX = 500
PERSONA_INTERESTS_MAX = 10


def clean_persona(changes: dict) -> dict:
    """Validate the persona fields the user edited (same shape the AI produces); unknown keys are refused."""
    allowed = {"language", "style", "interests", "message_length", "emoji", "quirks"}
    unknown = set(changes) - allowed
    if unknown:
        raise InteractionError(f"Unknown persona fields: {sorted(unknown)}", code="INVALID_PERSONA")
    out: dict = {}
    for key in ("style", "quirks"):
        if key in changes:
            value = str(changes[key] or "").strip()
            if len(value) > PERSONA_TEXT_MAX:
                raise InteractionError(
                    f"Persona field {key!r} is longer than {PERSONA_TEXT_MAX} characters",
                    code="INVALID_PERSONA",
                    params={"field": key, "max": PERSONA_TEXT_MAX},
                )
            out[key] = value
    if "language" in changes:
        language = normalize_language(changes["language"])
        if language is None:
            raise InteractionError("Persona language is required", code="INVALID_PERSONA", params={"field": "language"})
        out["language"] = language
    if "interests" in changes:
        interests = [str(i).strip() for i in (changes["interests"] or []) if str(i).strip()]
        if len(interests) > PERSONA_INTERESTS_MAX or any(len(i) > 64 for i in interests):
            raise InteractionError(
                f"At most {PERSONA_INTERESTS_MAX} interests, up to 64 characters each",
                code="INVALID_PERSONA",
                params={"field": "interests", "max": PERSONA_INTERESTS_MAX},
            )
        out["interests"] = interests
    for key, options in (("message_length", PERSONA_LENGTHS), ("emoji", PERSONA_EMOJI)):
        if key in changes:
            if changes[key] not in options:
                raise InteractionError(
                    f"Persona field {key!r} must be one of: {', '.join(options)}",
                    code="INVALID_PERSONA",
                    params={"field": key},
                )
            out[key] = changes[key]
    return out


def update_persona(account: TgAccount, changes: dict) -> dict:
    """Edit the account's persona by hand: the given fields replace the old ones, the rest stays. Caller commits."""
    account.persona = {**(account.persona or {}), **clean_persona(changes)}
    return account.persona


# ---- members ----


async def add_members(db: AsyncSession, group: InteractionGroup, account_ids: list[int]) -> list[InteractionMember]:
    """Add accounts of the group's owner. A member that left (safety rules or by hand) comes back; a member that is
    already active is left alone. In a running group a new member starts within a minute. Caller commits."""
    ids = list(dict.fromkeys(account_ids))
    owned = set(await db.scalars(select(TgAccount.id).where(TgAccount.id.in_(ids), TgAccount.user_id == group.user_id)))
    if owned != set(ids):
        raise InteractionError(
            "Some accounts do not exist or belong to another user", code="NOT_FOUND", kind="not_found"
        )
    existing = {m.account_id: m for m in group.members}
    now, rng = _now(), random.Random()
    changed = []
    for account_id in ids:
        member = existing.get(account_id)
        if member is not None and member.status == InteractionMemberStatus.ACTIVE:
            continue
        if member is None:
            member = InteractionMember(group_id=group.id, account_id=account_id)
            group.members.append(member)
        member.status, member.left_reason, member.paused_until = InteractionMemberStatus.ACTIVE, None, None
        if group.status == InteractionGroupStatus.ACTIVE:
            from app.services.interaction.scheduler import next_window_start  # scheduler imports this module

            member.next_action_at = next_window_start(group, now) + timedelta(seconds=rng.uniform(0, 60))
        else:
            member.next_action_at = None
        changed.append(member)
    await db.flush()
    return changed


async def remove_member(db: AsyncSession, group: InteractionGroup, account_id: int) -> int:
    """Take an account out of the group and close its open dialogs. Returns the number of closed dialogs."""
    member = next((m for m in group.members if m.account_id == account_id), None)
    if member is None:
        raise InteractionError("The account is not in the group", code="NOT_FOUND", kind="not_found")
    pairs = list(
        await db.scalars(
            select(InteractionPair).where(
                InteractionPair.group_id == group.id,
                InteractionPair.status == InteractionPairStatus.ACTIVE,
                or_(InteractionPair.account_a_id == account_id, InteractionPair.account_b_id == account_id),
            )
        )
    )
    now = _now()
    for pair in pairs:
        pair.status, pair.closed_at = InteractionPairStatus.CLOSED, now
    group.members.remove(member)
    await db.flush()
    return len(pairs)


# ---- personas ----


async def ensure_persona(
    db: AsyncSession,
    account: TgAccount,
    *,
    regenerate: bool = False,
    hint: str | None = None,
    ai_client: anthropic.AsyncAnthropic | None = None,
) -> dict:
    """The account's persona, generated by AI on first use (language = the account's client language)."""
    if account.persona and not regenerate:
        return account.persona
    persona, usage, model = await generate_persona(
        name=account.first_name, language=lang_code(account), hint=hint, client=ai_client
    )
    account.persona = persona
    await record_usage(db, account.user_id, "persona", model, usage)
    return persona


# ---- pairs ----


def ordered(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


async def open_pair(
    db: AsyncSession,
    group_id: int,
    a_id: int,
    b_id: int,
    rng: random.Random | None = None,
    language: str | None = None,
) -> InteractionPair:
    """The active dialog of two accounts in the group, or a new one on a fresh topic. A dialog started in another
    language than the group's current one is closed: switching language mid-chat looks unnatural and the AI
    follows the language of the history anyway."""
    first, second = ordered(a_id, b_id)
    pairs = list(
        await db.scalars(
            select(InteractionPair)
            .where(
                InteractionPair.group_id == group_id,
                InteractionPair.account_a_id == first,
                InteractionPair.account_b_id == second,
            )
            .order_by(InteractionPair.id)
        )
    )
    active = next((p for p in pairs if p.status == InteractionPairStatus.ACTIVE), None)
    if active is not None and active.language == language:
        return active
    if active is not None:
        active.status, active.closed_at = InteractionPairStatus.CLOSED, _now()
    previous = pairs[-1] if pairs else None
    talked = [p.topic for p in pairs if p.topic]
    pair = InteractionPair(
        created_at=_now(),  # set here: the dialog history is cut at this moment
        group_id=group_id,
        account_a_id=first,
        account_b_id=second,
        topic=pick_topic(rng, exclude=talked[-1] if talked else None),
        language=language,
        summary=", ".join(talked[-5:]) or None,
        # Peers found for the previous dialog stay valid.
        a_peer_hash=previous.a_peer_hash if previous else None,
        b_peer_hash=previous.b_peer_hash if previous else None,
        contacts_added=previous.contacts_added if previous else False,
    )
    db.add(pair)
    await db.flush()
    return pair


async def active_dialogs(db: AsyncSession, account_id: int) -> int:
    rows = await db.scalars(
        select(InteractionPair.id).where(
            InteractionPair.status == InteractionPairStatus.ACTIVE,
            or_(InteractionPair.account_a_id == account_id, InteractionPair.account_b_id == account_id),
        )
    )
    return len(list(rows))


# ---- one dialog step ----


@dataclass(slots=True)
class StepResult:
    status: str  # sent / ended / reacted / nothing / no_peer / ai_error / not_ready
    pair_id: int | None = None
    text: str | None = None
    code: str | None = None
    tokens: int = 0
    reacted: bool = False


# Reactions in private chats: every ordinary emoji is allowed (custom emoji are not used here).
PRIVATE_CHAT_REACTIONS = {"type": "all", "custom": False}


async def _partner_peer(
    db: AsyncSession, pair: InteractionPair, sender: TgAccount, receiver: TgAccount, client: TelegramClient
) -> InputPeerUser | None:
    """Receiver's peer as seen by the sender (cached in the pair); None when it cannot be found."""
    sender_is_a = sender.id == pair.account_a_id
    try:
        found = await find_partner(client, receiver, pair.a_peer_hash if sender_is_a else pair.b_peer_hash)
    except PeerNotFound as exc:
        log.info("Interaction pair %s: %s", pair.id, exc)
        return None
    if sender_is_a:
        pair.a_peer_hash = found.peer.access_hash
    else:
        pair.b_peer_hash = found.peer.access_hash
    pair.contacts_added = pair.a_peer_hash is not None and pair.b_peer_hash is not None
    return found.peer


async def react_to_partner(
    client: TelegramClient,
    peer: InputPeerUser,
    sender: TgAccount,
    view: DialogView,
    *,
    chance: int,
    limiter: ReactionLimiter | None,
    rng: random.Random | None = None,
) -> bool:
    """With `chance` %, put a reaction on the partner's last message (not twice, within the account's limits)."""
    rng = rng or random.Random()
    if limiter is None or not view.incoming or rng.random() * 100 >= chance:
        return False
    message = view.incoming[-1]
    if not can_react_to(message, _now()) or not await limiter.allow(sender.id):
        return False
    reaction = choose_reaction(rng, sender.id, sender.is_premium, PRIVATE_CHAT_REACTIONS, message)
    if reaction is None:
        return False
    try:
        await react(client, peer, message, reaction)
    except STOP_ERRORS:
        raise
    except tg_errors.RPCError as exc:  # message deleted, reactions limited, ...: just skip
        log.info("Interaction reaction of account %s failed: %s", sender.id, exc)
        return False
    await limiter.add(sender.id)
    return True


# ---- spreading the account's daily lines over its dialogs (owner's request 2026-11-10: "5 of 5 dialogs") ----

MIN_DIALOG_LINES = 3  # an account's lines in one dialog are never capped below this
START_RESERVE = 2  # lines kept for each dialog the account may still start today


async def sent_since(db: AsyncSession, account_id: int, since: datetime) -> int:
    """Lines the account wrote since `since`, in any group (the per-account limit)."""
    return (
        await db.scalar(
            select(func.count())
            .select_from(InteractionMessage)
            .where(InteractionMessage.sender_account_id == account_id, InteractionMessage.created_at >= since)
        )
        or 0
    )


async def dialogs_started_since(db: AsyncSession, account_id: int, since: datetime) -> int:
    """Dialogs the account itself started (wrote the first message) since `since`, in any group: the limit of new
    dialogs. Dialogs it was invited to and attempts that sent nothing do not count."""
    return (
        await db.scalar(
            select(func.count())
            .select_from(InteractionPair)
            .where(InteractionPair.started_by == account_id, InteractionPair.created_at >= since)
        )
        or 0
    )


@dataclass(slots=True, frozen=True)
class LineBudget:
    lines_left: int  # the account's lines left today (all groups)
    starts_left: int  # dialogs it may still start today
    per_dialog: int | None  # its lines in one dialog at most (None: no cap)

    @property
    def free(self) -> int:
        """Lines left beyond the reserve for the dialogs it has yet to start."""
        return self.lines_left - self.starts_left * START_RESERVE

    @property
    def save_for_starts(self) -> bool:
        """Only the reserve is left: current dialogs end, the rest goes to new ones."""
        return self.starts_left > 0 and self.lines_left > 0 and self.free <= 0


async def line_budget(db: AsyncSession, account_id: int, now: datetime | None = None) -> LineBudget:
    """How the account's daily lines are spread so it can start all its new dialogs (e.g. 30 lines, 5 dialogs:
    at most 6 lines per dialog, and 2 lines kept for each dialog not started yet)."""
    now = now or _now()
    limits = await account_limits(db)
    lines, starts = limits["interaction_max_messages_per_day"], limits["interaction_max_new_dialogs_per_day"]
    since = now - timedelta(days=1)
    lines_left = max(0, lines - await sent_since(db, account_id, since))
    starts_left = max(0, starts - await dialogs_started_since(db, account_id, since))
    # The lines left are shared by the dialogs still ahead: about as many come from the partners as the account
    # starts itself (30 lines, 5 own dialogs -> 3 lines per dialog at first). Once all its dialogs are started,
    # the rest of the day's lines go to the dialogs it is in (no cap per dialog).
    per_dialog = max(MIN_DIALOG_LINES, lines_left // (2 * starts_left)) if starts_left > 0 else None
    return LineBudget(lines_left=lines_left, starts_left=starts_left, per_dialog=per_dialog)


async def must_wrap_up(db: AsyncSession, pair: InteractionPair, sender_id: int, budget: LineBudget) -> bool:
    """The next line of `sender` in this dialog is its goodbye: its share of lines for the dialog is (almost) used,
    or only the reserve for new dialogs is left. A dialog it has just started may still use that dialog's reserve."""
    if pair.messages_count == 0:
        return False  # the first message opens the dialog
    mine = (
        await db.scalar(
            select(func.count())
            .select_from(InteractionMessage)
            .where(InteractionMessage.pair_id == pair.id, InteractionMessage.sender_account_id == sender_id)
        )
        or 0
    )
    if budget.per_dialog is not None and mine + 1 >= budget.per_dialog:
        return True
    if budget.save_for_starts:  # its own new dialog gets exactly its reserve: the opening line and a goodbye
        return not (pair.started_by == sender_id and mine + 1 < START_RESERVE)
    return False


async def dialog_step(
    db: AsyncSession,
    group_id: int,
    sender: TgAccount,
    receiver: TgAccount,
    client: TelegramClient,
    *,
    ai_client: anthropic.AsyncAnthropic | None = None,
    sleep: Sleep = asyncio.sleep,
    rng: random.Random | None = None,
    limiter: ReactionLimiter | None = None,
    reaction_chance: int | None = None,
    ai_semaphore: asyncio.Semaphore | None = None,
) -> StepResult:
    """`sender` reads its private chat with `receiver`, sometimes reacts to the partner's last message, the AI writes
    the next line, it is typed and sent. Telegram errors (FloodWait, PeerFlood, ...) propagate to the caller.
    Commits."""
    if sender.status != AccountStatus.ACTIVE or receiver.status != AccountStatus.ACTIVE:
        return StepResult("not_ready", code="ACCOUNT_NOT_ACTIVE")
    group = await db.get(InteractionGroup, group_id)
    if group is None:
        raise InteractionError(f"Interaction group #{group_id} not found", code="NOT_FOUND", kind="not_found")
    pair = await open_pair(db, group_id, sender.id, receiver.id, rng, language=group.language)
    peer = await _partner_peer(db, pair, sender, receiver, client)
    if peer is None:
        await db.commit()
        return StepResult("no_peer", pair.id, code="PEER_NOT_FOUND")

    settings = get_settings()
    view = await read_dialog(client, peer, settings.interaction_history_window, since=pair.created_at)
    await mark_read(client, peer, view.last_incoming_id)
    chance = settings.interaction_reaction_chance if reaction_chance is None else reaction_chance
    reacted = await react_to_partner(client, peer, sender, view, chance=chance, limiter=limiter, rng=rng)
    wrap_up = await must_wrap_up(db, pair, sender.id, await line_budget(db, sender.id))
    try:
        persona = await ensure_persona(db, sender, ai_client=ai_client)
        await db.commit()  # no DB connection is held during the AI call and the typing pause
        async with ai_semaphore or contextlib.nullcontext():
            line = await compose_line(
                persona=persona,
                name=sender.first_name,
                partner_name=receiver.first_name,
                topic=pair.topic or pick_topic(rng),
                summary=pair.summary,
                history=view.turns,
                language=group.language,
                wrap_up=wrap_up,
                client=ai_client,
            )
    except AiError as exc:
        await db.commit()
        return StepResult("ai_error", pair.id, code=exc.code, reacted=reacted)
    await record_usage(db, sender.user_id, "interaction", line.model, line.usage)
    await db.commit()

    message = await send_typed(client, peer, line.text, sleep=sleep, rng=rng)
    now = _now()
    db.add(
        InteractionMessage(
            group_id=group_id,
            pair_id=pair.id,
            sender_account_id=sender.id,
            receiver_account_id=receiver.id,
            text=line.text,
            tg_message_id=message.id,
            ai_tokens=line.usage.total,
            created_at=now,  # the service's clock, like the pair's: the daily / hourly limits count by it
        )
    )
    if pair.messages_count == 0:
        pair.started_by = sender.id
    pair.messages_count += 1
    pair.last_sender_id = sender.id
    pair.last_message_at = now
    status = "sent"
    if line.end_dialog and (pair.messages_count >= 2 or wrap_up):
        pair.status, pair.closed_at, status = InteractionPairStatus.CLOSED, now, "ended"
    await db.commit()
    return StepResult(status, pair.id, line.text, tokens=line.usage.total, reacted=reacted)


async def react_step(
    db: AsyncSession,
    group_id: int,
    sender: TgAccount,
    receiver: TgAccount,
    client: TelegramClient,
    *,
    limiter: ReactionLimiter | None,
    rng: random.Random | None = None,
) -> StepResult:
    """Only open the active dialog, read it and react to the partner's last message (no reply). Commits."""
    if sender.status != AccountStatus.ACTIVE or receiver.status != AccountStatus.ACTIVE:
        return StepResult("not_ready", code="ACCOUNT_NOT_ACTIVE")
    group = await db.get(InteractionGroup, group_id)
    if group is None:
        raise InteractionError(f"Interaction group #{group_id} not found", code="NOT_FOUND", kind="not_found")
    pair = await open_pair(db, group_id, sender.id, receiver.id, rng, language=group.language)
    peer = await _partner_peer(db, pair, sender, receiver, client)
    if peer is None:
        await db.commit()
        return StepResult("no_peer", pair.id, code="PEER_NOT_FOUND")
    view = await read_dialog(client, peer, 5, since=pair.created_at)
    await mark_read(client, peer, view.last_incoming_id)
    reacted = await react_to_partner(client, peer, sender, view, chance=100, limiter=limiter, rng=rng)
    await db.commit()
    return StepResult("reacted" if reacted else "nothing", pair.id, reacted=reacted)


BROWSE_RETRY_AFTER = timedelta(hours=6)  # a failed AI pick is not asked again sooner


@dataclass(slots=True, frozen=True)
class BrowsePicks:
    chat_ids: frozenset[int]  # Chat.id of the account's own chats (may be empty: nothing fits the interests)
    topics: tuple[str, ...]


def _browse_basis(persona: dict[str, Any], chat_ids: list[int]) -> str:
    interests = sorted(str(i).lower() for i in persona.get("interests") or [])
    raw = json.dumps([interests, sorted(chat_ids)], ensure_ascii=False)
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


async def browse_picks(
    db: AsyncSession,
    account: TgAccount,
    *,
    ai_semaphore: asyncio.Semaphore | None = None,
    ai_client: anthropic.AsyncAnthropic | None = None,
    now: datetime | None = None,
) -> BrowsePicks | None:
    """The chats and topics that fit the account's persona (ADR-037), asked from the AI once and kept in
    `TgAccount.browse_picks` until the interests or the account's chats change. None = browse at random: no chats,
    no interests, or the AI failed (asked again after BROWSE_RETRY_AFTER). An empty pick is kept too: the account
    then browses all its chats and likes as usual, and the AI is not asked again for the same chats. Caller commits."""
    now = now or datetime.now(UTC)
    rows = (
        await db.execute(
            select(Chat.id, Chat.type, Chat.title)
            .join(AccountChat, AccountChat.chat_id == Chat.id)
            .where(AccountChat.account_id == account.id, AccountChat.is_member.is_(True))
            .order_by(Chat.id)
        )
    ).all()
    if not rows:
        return None
    try:
        persona = await ensure_persona(db, account, ai_client=ai_client)
    except AiError as exc:
        log.warning("No persona for browsing of account %s: %s", account.id, exc.code)
        return None
    if not persona.get("interests"):
        return None
    basis = _browse_basis(persona, [r.id for r in rows])
    saved = account.browse_picks or {}
    if saved.get("basis") == basis:
        if "error" not in saved:
            return BrowsePicks(frozenset(saved.get("chat_ids") or ()), tuple(saved.get("topics") or ()))
        if now - datetime.fromisoformat(saved["at"]) < BROWSE_RETRY_AFTER:
            return None
    chats = [(r.id, r.type.value, r.title or "") for r in rows]
    try:
        async with ai_semaphore or contextlib.nullcontext():
            chat_ids, topics, usage, model = await pick_browse_chats(persona=persona, chats=chats, client=ai_client)
    except AiError as exc:
        log.warning("AI could not pick browsing chats of account %s: %s", account.id, exc.code)
        account.browse_picks = {"basis": basis, "error": exc.code, "at": now.isoformat()}
        return None
    await record_usage(db, account.user_id, "persona", model, usage)
    account.browse_picks = {"basis": basis, "chat_ids": chat_ids, "topics": topics, "at": now.isoformat()}
    return BrowsePicks(frozenset(chat_ids), tuple(topics))


async def browse_step(
    runner: ActivityRunner,
    client: TelegramClient,
    account: TgAccount,
    seconds: float,
    reaction_chance: int,
    scope: ActivityScope = ActivityScope.BOTH,
    picks: BrowsePicks | None = None,
) -> ActivityStats:
    """Scroll the account's chats and channels, view posts and sometimes like them (ActivityRunner, ADR-018); the
    persona's own chats and topics come first (ADR-037)."""
    options = ActivityOptions(
        scope=scope,
        reaction_chance=reaction_chance,
        preferred_chat_ids=picks.chat_ids if picks else frozenset(),
        topics=picks.topics if picks else (),
    )
    return await runner.run(client, account, seconds, options)
