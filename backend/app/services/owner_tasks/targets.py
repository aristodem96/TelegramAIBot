"""Targets of global owner tasks (ADR-036): parsing what the owner typed, and finding it with an account's client."""

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient, functions
from telethon import errors as tg_errors
from telethon.tl import types as tl

from app.models import AccountChat, Chat
from app.models.enums import ChatType, OwnerTargetKind
from app.services.telegram.join_links import JoinLink, LinkError, LinkKind, parse_link

_USERNAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,31}$")
_TME_HOSTS = {"t.me", "telegram.me", "telegram.dog", "www.t.me"}


class TargetError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class Target:
    kind: OwnerTargetKind
    link: JoinLink | None = None  # chat: username or invite
    username: str | None = None  # comments: the channel; user: the person
    post_id: int | None = None  # comments: the post (None = the latest post with comments)
    channel_id: int | None = None  # a private chat / channel by its t.me/c/ID link (accounts that are in it)


def _username(value: str) -> str:
    if not _USERNAME.match(value):
        raise TargetError("INVALID_TARGET", f"Invalid username: {value}")
    return value


def _path(raw: str) -> list[str]:
    value = raw.strip()
    if value.startswith("@"):
        return [value[1:]]
    if "://" not in value and "/" in value:
        value = "https://" + value
    if "://" in value:
        url = urlparse(value)
        if url.netloc.lower() not in _TME_HOSTS:
            raise TargetError("INVALID_TARGET", f"Not a Telegram link: {raw}")
        return [p for p in url.path.split("/") if p]
    return [value]


def _private(kind: OwnerTargetKind, parts: list[str]) -> Target:
    """t.me/c/<id>[/<message>]: a private group (the message is ignored) or a post of a private channel."""
    if kind == OwnerTargetKind.USER or len(parts) not in (2, 3) or not all(p.isdigit() for p in parts[1:]):
        raise TargetError("INVALID_TARGET", "A private link looks like t.me/c/123456/78")
    post_id = int(parts[2]) if kind == OwnerTargetKind.COMMENTS and len(parts) == 3 else None
    return Target(kind, channel_id=int(parts[1]), post_id=post_id)


def parse_target(kind: OwnerTargetKind, raw: str) -> Target:
    raw = (raw or "").strip()
    if not raw:
        raise TargetError("INVALID_TARGET", "The target is empty")
    if "/c/" in raw:
        parts = _path(raw)
        if parts and parts[0] == "c":
            return _private(kind, parts)
    if kind == OwnerTargetKind.CHAT:
        try:
            link = parse_link(raw)
        except LinkError as exc:
            raise TargetError("INVALID_TARGET", str(exc)) from exc
        if link.kind == LinkKind.CHATLIST:
            raise TargetError("INVALID_TARGET", "A folder link is not a chat")
        return Target(kind, link=link)
    parts = _path(raw)
    if not parts or parts[0] in ("c", "joinchat", "addlist") or parts[0].startswith("+"):
        raise TargetError("INVALID_TARGET", "Give a public @username, a t.me/username link or a t.me/c/ link")
    if kind == OwnerTargetKind.USER:
        if len(parts) != 1:
            raise TargetError("INVALID_TARGET", "Give the person's @username")
        return Target(kind, username=_username(parts[0]))
    if len(parts) > 2 or (len(parts) == 2 and not parts[1].isdigit()):
        raise TargetError("INVALID_TARGET", "Give a channel post link: t.me/channel/123")
    return Target(kind, username=_username(parts[0]), post_id=int(parts[1]) if len(parts) == 2 else None)


# ---- with a connected client ----


class NotMember(Exception):
    """The account is not in the chat and joining is off (or Telegram only took a join request)."""

    def __init__(self, code: str = "NOT_MEMBER") -> None:
        super().__init__(code)
        self.code = code


async def resolve_username(client: TelegramClient, username: str) -> object:
    try:
        return await client.get_entity(username)
    except ValueError as exc:  # Telethon: 'No user has "x" as username'
        raise TargetError("NOT_FOUND", f"Nobody uses @{username}") from exc


async def chat_peer(client: TelegramClient, link: JoinLink, auto_join: bool) -> tuple[object, bool]:
    """The group to write to, joined first when needed. Returns (entity, joined_now)."""
    if link.kind == LinkKind.USERNAME:
        entity = await resolve_username(client, link.value)
        if isinstance(entity, tl.User):
            raise TargetError("NOT_A_GROUP", "The link points to a user or bot, not a chat")
        if isinstance(entity, tl.Channel) and entity.broadcast:
            raise TargetError("IS_CHANNEL", "This is a channel: choose comments to a post as the target")
        if not getattr(entity, "left", False):
            return entity, False
        if not auto_join:
            raise NotMember()
        try:
            await client(functions.channels.JoinChannelRequest(entity))
        except tg_errors.InviteRequestSentError as exc:
            raise NotMember("JOIN_REQUESTED") from exc
        except tg_errors.UserAlreadyParticipantError:
            return entity, False
        return entity, True

    check = await client(functions.messages.CheckChatInviteRequest(link.value))
    if isinstance(check, tl.ChatInviteAlready):
        return check.chat, False
    if not auto_join:
        raise NotMember()
    try:
        updates = await client(functions.messages.ImportChatInviteRequest(link.value))
    except tg_errors.InviteRequestSentError as exc:
        raise NotMember("JOIN_REQUESTED") from exc
    except tg_errors.UserAlreadyParticipantError:
        check = await client(functions.messages.CheckChatInviteRequest(link.value))
        if isinstance(check, tl.ChatInviteAlready):
            return check.chat, False
        raise
    chats = getattr(updates, "chats", None) or []
    if not chats:
        raise TargetError("JOIN_FAILED", "Telegram did not return the chat after joining")
    return chats[0], True


async def channel_peer(client: TelegramClient, username: str, auto_join: bool) -> tuple[object, bool]:
    entity = await resolve_username(client, username)
    if not (isinstance(entity, tl.Channel) and entity.broadcast):
        raise TargetError("NOT_A_CHANNEL", "Comments need a channel link")
    if getattr(entity, "left", False) and auto_join:
        try:
            await client(functions.channels.JoinChannelRequest(entity))
            return entity, True
        except tg_errors.UserAlreadyParticipantError:
            pass
    return entity, False


async def join_discussion(client: TelegramClient, channel: object) -> bool:
    """Join the channel's discussion group (channels that let only members comment)."""
    full = await client(functions.channels.GetFullChannelRequest(channel))  # type: ignore[arg-type]
    linked = full.full_chat.linked_chat_id
    group = next((c for c in full.chats if c.id == linked), None)
    if group is None:
        raise TargetError("COMMENTS_DISABLED", "The channel has no comments")
    try:
        await client(functions.channels.JoinChannelRequest(group))
    except tg_errors.InviteRequestSentError as exc:
        raise NotMember("JOIN_REQUESTED") from exc
    except tg_errors.UserAlreadyParticipantError:
        return False
    return True


async def private_peer(
    db: AsyncSession, account_id: int, channel_id: int, kind: OwnerTargetKind
) -> tl.InputPeerChannel:
    """A private group / channel the account is in, from its synced chats (a private chat cannot be joined without an
    invite, so an account that is not in it is skipped)."""
    row = (
        await db.execute(
            select(Chat, AccountChat.access_hash)
            .join(AccountChat, AccountChat.chat_id == Chat.id)
            .where(
                Chat.tg_chat_id == int(f"-100{channel_id}"),
                AccountChat.account_id == account_id,
                AccountChat.is_member.is_(True),
            )
        )
    ).first()
    if row is None or row[1] is None:
        raise NotMember()
    chat, access_hash = row
    if kind == OwnerTargetKind.COMMENTS and chat.type != ChatType.CHANNEL:
        raise TargetError("NOT_A_CHANNEL", "Comments need a channel link")
    if kind == OwnerTargetKind.CHAT and chat.type == ChatType.CHANNEL:
        raise TargetError("IS_CHANNEL", "This is a channel: choose comments to a post as the target")
    return tl.InputPeerChannel(channel_id=channel_id, access_hash=access_hash)


def message_link(entity: object, message_id: int, *, post_id: int | None = None) -> str | None:
    """A t.me link to the sent message (None for private messages)."""
    if isinstance(entity, tl.User):
        return None
    if isinstance(entity, tl.InputPeerChannel):  # a private chat by its t.me/c/ link
        if post_id is not None:
            return f"https://t.me/c/{entity.channel_id}/{post_id}?comment={message_id}"
        return f"https://t.me/c/{entity.channel_id}/{message_id}"
    username = getattr(entity, "username", None)
    if post_id is not None and username:
        return f"https://t.me/{username}/{post_id}?comment={message_id}"
    if username:
        return f"https://t.me/{username}/{message_id}"
    if isinstance(entity, tl.Channel):
        return f"https://t.me/c/{entity.id}/{message_id}"
    return None
