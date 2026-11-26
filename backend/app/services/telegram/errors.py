"""Catalog of Telegram (Telethon) send errors: stable code, category, message and recommendation.

The category drives what the publisher does; code/message/hint go to the publication log and analytics.
Matching is by exception class name, so a missing class in a Telethon version never breaks imports.
"""

from dataclasses import dataclass
from enum import StrEnum

from telethon import errors as tg_errors


class ErrorCategory(StrEnum):
    RETRY = "retry"  # temporary (slow mode): reschedule the publication
    ACCOUNT_PAUSE = "account_pause"  # FloodWait / PeerFlood: pause the whole account, reschedule
    ACCOUNT_DEAD = "account_dead"  # session revoked / account deleted
    ACCOUNT_FROZEN = "account_frozen"  # Telegram froze the account (ADR-065): read-only until an appeal wins
    CHAT_GONE = "chat_gone"  # account no longer in the group / banned / group deleted
    CHAT_FORBIDDEN = "chat_forbidden"  # account is in the group but cannot send this content
    CONTENT = "content"  # the post itself is invalid
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ErrorInfo:
    code: str
    category: ErrorCategory
    message: str
    hint: str


def _e(code: str, category: ErrorCategory, message: str, hint: str) -> ErrorInfo:
    return ErrorInfo(code, category, message, hint)


C = ErrorCategory
PAID_MESSAGES_KEY = "_PaidMessages"
TOPIC_CLOSED_KEY = "_TopicClosed"
CATALOG: dict[str, ErrorInfo] = {
    # A frozen account (ADR-065). FROZEN_METHOD_INVALID is a 420 like FloodWait, but no wait ends it; a peer a frozen
    # account may not reach answers FROZEN_PARTICIPANT_MISSING (400): the chat is fine, the account is not.
    "FrozenMethodInvalidError": _e(
        "ACCOUNT_FROZEN",
        C.ACCOUNT_FROZEN,
        "Telegram froze the account for violating its terms",
        "Appeal from the account page; other accounts take its sends",
    ),
    "FrozenParticipantMissingError": _e(
        "ACCOUNT_FROZEN",
        C.ACCOUNT_FROZEN,
        "Telegram froze the account for violating its terms",
        "Appeal from the account page; other accounts take its sends",
    ),
    "FloodWaitError": _e(
        "FLOOD_WAIT",
        C.ACCOUNT_PAUSE,
        "Telegram limited the account for too frequent actions",
        "The account is paused automatically; increase the interval between messages",
    ),
    "SlowModeWaitError": _e(
        "SLOW_MODE", C.RETRY, "Slow mode is enabled in the group", "The publication is rescheduled automatically"
    ),
    "PeerFloodError": _e(
        "PEER_FLOOD",
        C.ACCOUNT_PAUSE,
        "Telegram restricted the account for spam reports",
        "Check the account in @SpamBot; reduce sending volume",
    ),
    "ChatWriteForbiddenError": _e(
        "CHAT_WRITE_FORBIDDEN",
        C.CHAT_FORBIDDEN,
        "The account cannot write to this group",
        "Ask the group admin for rights or exclude the group",
    ),
    "ChatSendPlainForbiddenError": _e(
        "TEXT_FORBIDDEN", C.CHAT_FORBIDDEN, "Text messages are forbidden in this group", "Exclude the group"
    ),
    "ChatSendMediaForbiddenError": _e(
        "MEDIA_FORBIDDEN", C.CHAT_FORBIDDEN, "Media is forbidden in this group", "Send text-only posts here"
    ),
    "ChatSendPhotosForbiddenError": _e(
        "MEDIA_FORBIDDEN", C.CHAT_FORBIDDEN, "Photos are forbidden in this group", "Send text-only posts here"
    ),
    "ChatSendVideosForbiddenError": _e(
        "MEDIA_FORBIDDEN", C.CHAT_FORBIDDEN, "Videos are forbidden in this group", "Send text-only posts here"
    ),
    "ChatSendGifsForbiddenError": _e(
        "MEDIA_FORBIDDEN", C.CHAT_FORBIDDEN, "GIFs are forbidden in this group", "Remove GIFs from the post"
    ),
    # Paid messages (Telegram Stars): Telethon has no class for `ALLOW_PAYMENT_REQUIRED_<stars>`, so `classify` finds
    # it by the text of the error; this key is only the catalog slot of its code and category.
    PAID_MESSAGES_KEY: _e(
        "PAID_MESSAGES",
        C.CHAT_FORBIDDEN,
        "Messages in this chat are paid (Telegram Stars)",
        "Exclude the group or leave it: a free message cannot be sent here",
    ),
    # A forum group whose topic is closed: only admins may write. Also found by the text (no Telethon class).
    TOPIC_CLOSED_KEY: _e(
        "TOPIC_CLOSED",
        C.CHAT_FORBIDDEN,
        "The topic of this forum group is closed: only admins can write",
        "Exclude the group or leave it",
    ),
    "TopicDeletedError": _e(
        "TOPIC_DELETED", C.CHAT_FORBIDDEN, "The topic of this forum group was deleted", "Re-sync the account groups"
    ),
    "ChatRestrictedError": _e(
        "CHAT_RESTRICTED", C.CHAT_FORBIDDEN, "The account is restricted in this group", "Exclude the group"
    ),
    "ChatGuestSendForbiddenError": _e(
        "GUEST_FORBIDDEN", C.CHAT_FORBIDDEN, "Only group members can write here", "Re-join the group"
    ),
    "ChatAdminRequiredError": _e(
        "ADMIN_REQUIRED", C.CHAT_FORBIDDEN, "Admin rights are required for this action", "Exclude the group"
    ),
    "UserRestrictedError": _e(
        "ACCOUNT_RESTRICTED",
        C.ACCOUNT_PAUSE,
        "The account is restricted by Telegram",
        "Check the account in @SpamBot",
    ),
    "UserBannedInChannelError": _e(
        "BANNED_IN_GROUP", C.CHAT_GONE, "The account is banned in this group", "Exclude the group"
    ),
    "ChannelPrivateError": _e(
        "CHAT_PRIVATE", C.CHAT_GONE, "The group is private or the account was removed", "Re-sync the account groups"
    ),
    "ChannelInvalidError": _e("CHAT_INVALID", C.CHAT_GONE, "The group no longer exists", "Re-sync the account groups"),
    "ChatIdInvalidError": _e("CHAT_INVALID", C.CHAT_GONE, "The group no longer exists", "Re-sync the account groups"),
    "PeerIdInvalidError": _e("CHAT_INVALID", C.CHAT_GONE, "The group is not accessible", "Re-sync the account groups"),
    "MsgIdInvalidError": _e(
        "CHANNEL_POST_GONE", C.RETRY, "The channel post was deleted before commenting", "Retried with a fresh post"
    ),
    "MessageTooLongError": _e("TEXT_TOO_LONG", C.CONTENT, "Text is too long", "Shorten the post"),
    "MediaCaptionTooLongError": _e("CAPTION_TOO_LONG", C.CONTENT, "Caption is too long", "Shorten the caption"),
    "EntitiesTooLongError": _e("ENTITIES_TOO_LONG", C.CONTENT, "Too much formatting", "Simplify formatting"),
    "EntityBoundsInvalidError": _e(
        "ENTITY_BOUNDS", C.CONTENT, "Formatting is broken", "Re-save the post in the editor"
    ),
    "MessageEmptyError": _e("EMPTY", C.CONTENT, "The message is empty", "Add text or media"),
    "PremiumAccountRequiredError": _e(
        "PREMIUM_REQUIRED",
        C.CONTENT,
        "This content requires Telegram Premium",
        "Use a Premium account or enable custom emoji fallback",
    ),
    # Dead session
    "AuthKeyUnregisteredError": _e("SESSION_DEAD", C.ACCOUNT_DEAD, "Session was terminated", "Reconnect the account"),
    "SessionRevokedError": _e("SESSION_DEAD", C.ACCOUNT_DEAD, "Session was revoked", "Reconnect the account"),
    "SessionExpiredError": _e("SESSION_DEAD", C.ACCOUNT_DEAD, "Session expired", "Reconnect the account"),
    "AuthKeyDuplicatedError": _e(
        "SESSION_DUPLICATED",
        C.ACCOUNT_DEAD,
        "Session was used from two places at once and invalidated",
        "Reconnect the account and do not use the same session elsewhere",
    ),
    "UserDeactivatedError": _e("ACCOUNT_DELETED", C.ACCOUNT_DEAD, "The account was deleted", "Remove the account"),
    "UserDeactivatedBanError": _e(
        "ACCOUNT_BANNED", C.ACCOUNT_DEAD, "The account was banned by Telegram", "Remove the account"
    ),
}


def is_paid_messages_required(exc: BaseException) -> bool:
    """The group (or the person) takes Telegram Stars for a message: `403 ALLOW_PAYMENT_REQUIRED_<stars>`."""
    return isinstance(exc, tg_errors.RPCError) and "ALLOW_PAYMENT_REQUIRED" in (
        getattr(exc, "message", None) or str(exc)
    )


def is_topic_closed(exc: BaseException) -> bool:
    """`400 TOPIC_CLOSED`: the topic of a forum group is closed for ordinary members."""
    return isinstance(exc, tg_errors.RPCError) and "TOPIC_CLOSED" in (getattr(exc, "message", None) or str(exc))


def classify(exc: BaseException) -> ErrorInfo:
    if is_paid_messages_required(exc):
        return CATALOG[PAID_MESSAGES_KEY]
    if is_topic_closed(exc):
        return CATALOG[TOPIC_CLOSED_KEY]
    info = CATALOG.get(type(exc).__name__)
    if info is not None:
        return info
    if isinstance(exc, tg_errors.RPCError):
        return ErrorInfo(
            f"TG_{type(exc).__name__.removesuffix('Error').upper()}", C.UNKNOWN, str(exc), "Contact support"
        )
    return ErrorInfo("NETWORK", C.RETRY, f"{type(exc).__name__}: {exc}", "Will retry automatically")


def is_unexplained_bad_request(exc: BaseException) -> bool:
    """A 400 error without a specific Telethon class (unknown message): typical for spam-blocked accounts (ADR-019)."""
    return type(exc) is tg_errors.BadRequestError and not is_topic_closed(exc)  # a known reason is not a symptom


def wait_seconds(exc: BaseException) -> int | None:
    """Seconds Telegram asks to wait (FloodWait, SlowModeWait), if any."""
    seconds = getattr(exc, "seconds", None)
    return int(seconds) if isinstance(seconds, int) else None
