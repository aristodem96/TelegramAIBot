"""Was an interrupted send delivered after all? (ADR-067)

Every send is marked in the database (`send_started_at`) right before its request goes to Telegram. When the worker
stops before the answer is recorded (a deploy, a crash), the send is run again later, and Telegram may already have the
message: a blind repeat would post it twice. So the next attempt first reads the chat (one history request, as a client
does when it opens a chat): an outgoing message of the account with the same text, sent since the mark, is the post,
and it is recorded as sent instead of being sent again."""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, or_
from sqlalchemy.orm import InstrumentedAttribute
from telethon import TelegramClient
from telethon.errors import RPCError

CHECK_LIMIT = 20  # messages read from the mark on: the post is among the first of them
CLOCK_MARGIN = timedelta(seconds=15)  # the server's clock and Telegram's may differ by a few seconds
# A mark younger than this belongs to a send still under way, or to one cut off a moment ago whose job runs again in
# the restarted worker: the scheduler does not queue it a second time meanwhile (the mark also counts the attempt, so
# the job id would differ). An older mark: the job was lost, the scheduler queues the send again and it looks first.
IN_FLIGHT = timedelta(minutes=5)


def not_in_flight(mark: InstrumentedAttribute[datetime | None], now: datetime) -> ColumnElement[bool]:
    """The scheduler's condition: no send of the row is under way (see IN_FLIGHT)."""
    return or_(mark.is_(None), mark < now - IN_FLIGHT)


def refused(exc: BaseException) -> bool:
    """Telegram answered the send with a refusal (a 3xx / 4xx error: flood, forbidden, bad request ...), so nothing went
    out. A network failure, a server failure (500) or a timeout (-503) may come after the message was stored: unknown,
    the next attempt looks in the chat first."""
    code = getattr(exc, "code", None)
    return isinstance(exc, RPCError) and isinstance(code, int) and 300 <= abs(code) < 500


def _words(text: str | None) -> str:
    """Telegram trims the text it stores; spaces and line ends are compared loosely."""
    return " ".join((text or "").split())


def is_the_post(message: Any, text: str, has_media: bool) -> bool:
    """An outgoing message carrying the post: the same text (an album: the item with the caption), or, for a post
    without text, any media."""
    if not getattr(message, "out", False):
        return False
    if _words(text):
        return _words(getattr(message, "message", None)) == _words(text)
    return has_media and getattr(message, "media", None) is not None


async def find_sent(
    client: TelegramClient,
    peer: Any,
    since: datetime,
    text: str,
    has_media: bool,
    *,
    reply_to: int | None = None,
) -> Any | None:
    """The post if the account sent it to `peer` at `since` or later, else None. `reply_to`: a comment under that
    channel post (the comments thread is read instead of the channel)."""
    start = since - CLOCK_MARGIN
    messages = await client.get_messages(peer, limit=CHECK_LIMIT, offset_date=start, reverse=True, reply_to=reply_to)
    for message in messages or []:
        date = getattr(message, "date", None)
        if date is not None and date >= start and is_the_post(message, text, has_media):
            return message
    return None
