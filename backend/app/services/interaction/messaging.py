"""Telegram side of account interaction: find the partner, read the private chat, "typing..." and send."""

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from telethon import TelegramClient
from telethon import errors as tg_errors
from telethon.tl.functions.contacts import ImportContactsRequest, ResolveUsernameRequest
from telethon.tl.functions.messages import (
    GetDialogsRequest,
    GetHistoryRequest,
    ReadHistoryRequest,
    SendReactionRequest,
    SetTypingRequest,
)
from telethon.tl.types import (
    InputPeerEmpty,
    InputPeerUser,
    InputPhoneContact,
    Message,
    SendMessageCancelAction,
    SendMessageTypingAction,
    TypeReaction,
    User,
)

from app.core.config import get_settings
from app.models import TgAccount
from app.services.interaction.ai import Turn

TYPING_REFRESH = 4.5  # seconds: Telegram shows "typing..." for ~5-6 s after each SetTyping
DIALOGS_LOOKUP = 100  # the account's latest chats searched for a partner that wrote first
MIN_TYPING, MAX_TYPING = 2.0, 25.0

Sleep = Callable[[float], Awaitable[None]]


class PeerNotFound(Exception):
    """The partner cannot be found by phone (privacy), by username, nor among the account's chats."""


@dataclass(frozen=True, slots=True)
class FoundPeer:
    peer: InputPeerUser
    via: str  # cached / contact / username / dialog


async def find_partner(client: TelegramClient, partner: TgAccount, cached_hash: int | None) -> FoundPeer:
    """Peer of `partner` as seen by this client. Importing the phone as a contact is tried first:
    messaging contacts is much safer for fresh accounts than messaging strangers."""
    if cached_hash is not None:
        return FoundPeer(InputPeerUser(partner.tg_user_id, cached_hash), "cached")
    if partner.phone:
        contact = InputPhoneContact(client_id=random.randrange(1, 2**62), phone=partner.phone,
                                    first_name=partner.first_name or "Friend", last_name="")  # fmt: skip
        result = await client(ImportContactsRequest([contact]))
        user = next((u for u in result.users if isinstance(u, User) and u.id == partner.tg_user_id), None)
        if user is not None and user.access_hash is not None:
            return FoundPeer(InputPeerUser(user.id, user.access_hash), "contact")
    if partner.username:
        try:
            resolved = await client(ResolveUsernameRequest(partner.username))
        except (tg_errors.UsernameNotOccupiedError, tg_errors.UsernameInvalidError):
            resolved = None
        user = next((u for u in getattr(resolved, "users", []) if u.id == partner.tg_user_id), None)
        if user is not None and user.access_hash is not None:
            return FoundPeer(InputPeerUser(user.id, user.access_hash), "username")
    # The number finds only contacts (hidden by privacy) and there is no username, but the partner may have written
    # first: the private chat it opened is among the account's chats (one request, as a client opening its chat list).
    dialogs = await client(GetDialogsRequest(offset_date=None, offset_id=0, offset_peer=InputPeerEmpty(),
                                             limit=DIALOGS_LOOKUP, hash=0))  # fmt: skip
    user = next((u for u in getattr(dialogs, "users", []) if getattr(u, "id", None) == partner.tg_user_id), None)
    if user is not None and getattr(user, "access_hash", None) is not None:
        return FoundPeer(InputPeerUser(user.id, user.access_hash), "dialog")
    raise PeerNotFound(f"Account {partner.id} is not reachable by phone, username or an open chat")


@dataclass(slots=True)
class DialogView:
    turns: list[Turn]  # current dialog, oldest first
    last_incoming_id: int  # newest message from the partner (to mark the chat read), 0 if none
    incoming: list[Message]  # partner's messages of the current dialog, oldest first (to react to)


async def read_dialog(
    client: TelegramClient, peer: InputPeerUser, limit: int, since: datetime | None = None
) -> DialogView:
    """Last `limit` text messages of the private chat. With `since`, earlier messages (previous dialogs of the pair)
    are left out of the turns."""
    history = await client(GetHistoryRequest(peer=peer, offset_id=0, offset_date=None, add_offset=0, limit=limit,
                                             max_id=0, min_id=0, hash=0))  # fmt: skip
    messages = sorted((m for m in history.messages if isinstance(m, Message) and m.message), key=lambda m: m.id)
    last_incoming = max((m.id for m in messages if not m.out), default=0)
    if since is not None:
        messages = [m for m in messages if m.date is None or m.date >= since]
    return DialogView(
        turns=[Turn(mine=bool(m.out), text=m.message) for m in messages],
        last_incoming_id=last_incoming,
        incoming=[m for m in messages if not m.out],
    )


async def react(client: TelegramClient, peer: InputPeerUser, message: Message, reaction: TypeReaction) -> None:
    await client(SendReactionRequest(peer=peer, msg_id=message.id, reaction=[reaction], add_to_recent=True))


def typing_seconds(text: str, rng: random.Random | None = None) -> float:
    cps = get_settings().interaction_typing_chars_per_second
    jitter = (rng or random).uniform(0.8, 1.3)
    return min(max(len(text) / cps * jitter, MIN_TYPING), MAX_TYPING)


async def send_typed(
    client: TelegramClient,
    peer: InputPeerUser,
    text: str,
    *,
    sleep: Sleep = asyncio.sleep,
    rng: random.Random | None = None,
) -> Message:
    """Show "typing..." for a time proportional to the text, then send it."""
    left = typing_seconds(text, rng)
    while left > 0:
        await client(SetTypingRequest(peer, SendMessageTypingAction()))
        step = min(TYPING_REFRESH, left)
        await sleep(step)
        left -= step
    try:
        return await client.send_message(peer, text)
    except Exception:
        await client(SetTypingRequest(peer, SendMessageCancelAction()))
        raise


async def mark_read(client: TelegramClient, peer: InputPeerUser, max_id: int) -> None:
    if max_id:
        await client(ReadHistoryRequest(peer=peer, max_id=max_id))
