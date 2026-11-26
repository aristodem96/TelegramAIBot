"""Spam block detection (ADR-019).

Some accounts get a "mute" (long FloodWait / bare BadRequest) that lasts until the account messages @SpamBot,
so writing to SpamBot is not only a check but also a remedy: it is done right away, not after the FloodWait.

Spam-blocked accounts get PeerFlood / UserRestricted, but often just a bare 400 BadRequest (a message Telethon does not
know). Sending, joining and idle activity count such errors; on suspicion the account is put on a short hold and the
worker asks @SpamBot. Its answer decides: limited -> pause until the date SpamBot gives (or 24 h), free -> back to work,
no answer -> a longer precautionary pause.
"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient

from app.core.config import get_settings
from app.models import JoinItem, Publication, TgAccount
from app.models.enums import AccountEventType, AccountStatus, JoinItemStatus, PublicationStatus, SpamStatus
from app.services.events import account_event
from app.services.telegram.errors import is_unexplained_bad_request
from app.services.telegram.freeze import FROZEN

SPAMBOT = "SpamBot"
NO_REPLY = "no reply from @SpamBot"
FLOOD_SUFFIX = "_flood"  # trigger of a check after FloodWait: "publish_flood", "join_flood", "activity_flood"
FLOOD_CHECK_MARGIN = 10  # seconds after a FloodWait on messaging SpamBot itself before the next try
# Our own pause guesses that a SpamBot date replaces; any other pause (e.g. FloodWait) is only extended.
_GUESSED_PAUSES = {"PEER_FLOOD", "ACCOUNT_RESTRICTED"}
SUSPECTED = "SPAM_SUSPECTED"  # TgAccount.last_error while the account waits for the SpamBot check
BLOCKED = "SPAM_BLOCK"  # TgAccount.last_error when SpamBot confirmed the limit
TG_BLOCKED = "TG_BLOCKED"  # TgAccount.last_error when SpamBot says the account is blocked / frozen for ToS violations
# Codes of sends put off until the end of an account pause (Publication.error_code with status RETRY).
# Pauses for spam (suspicion, a confirmed limit or block, our guess after PeerFlood): a SpamBot "free" lifts them.
_SPAM_PAUSES = _GUESSED_PAUSES | {SUSPECTED, BLOCKED, TG_BLOCKED}
PAUSE_CODES = {"ACCOUNT_PAUSED", "FLOOD_WAIT", "PEER_FLOOD", "ACCOUNT_RESTRICTED", SUSPECTED, BLOCKED, TG_BLOCKED}

# SpamBot answers in the account's language (set by the session's lang_code). Free answers are checked first
# ("no existen limitaciones" must not match "limitad"). VERIFY / extend on live accounts: unknown texts are kept
# in the SPAM_CHECK event.
_FREE_MARKERS = (
    "free as a bird", "no limits are currently applied",  # en
    "libre como un pájaro", "no existen limitaciones",  # es
    "livre como um pássaro", "livre como um passarinho", "nenhuma limitação",  # pt
    "frei wie ein vogel", "keine einschränkungen",  # de
    "libre comme un oiseau", "libre comme l'air", "aucune limite",  # fr
    "libero come un uccello", "nessuna limitazione",  # it
    "kuş gibi özgür", "hiçbir sınırlama",  # tr
    "bebas seperti burung", "tidak ada batasan",  # id
    "свободен как птица", "свободны как птица", "свободен от каких-либо ограничений", "нет никаких ограничений",  # ru
    "вільні як птах", "вільний як птах", "немає жодних обмежень", "жодних обмежень",  # uk
)  # fmt: skip
# The account is blocked / frozen for violations of the Terms of Service (checked before "limited"): live answer
# 2026-11-11 "Your account was blocked for violations of the Telegram Terms of Service based on user reports ...".
_BLOCKED_MARKERS = (
    "was blocked", "has been blocked", "is blocked", "was frozen", "has been frozen", "is frozen", "account frozen",
    "terms of service",  # en
    "fue bloqueada", "ha sido bloqueada", "está bloqueada", "congelada", "términos de servicio",  # es
    "foi bloqueada", "está bloqueada", "termos de serviço",  # pt
    "wurde gesperrt", "ist gesperrt", "eingefroren", "nutzungsbedingungen",  # de
    "a été bloqué", "est bloqué", "gelé", "conditions d'utilisation",  # fr
    "è stato bloccato", "bloccato", "congelato", "termini di servizio",  # it
    "engellendi", "donduruldu", "hizmet şartları",  # tr
    "diblokir", "dibekukan", "ketentuan layanan",  # id
    "заблокирован", "заморожен", "условий использования", "условия использования",  # ru
    "заблоковано", "заблокований", "заморожено", "заморожений", "умов використання", "умови використання",  # uk
)  # fmt: skip
_LIMITED_MARKERS = (
    "limited", "restricted", "unfortunately",  # en
    "limitada", "restringida", "lamentablemente", "desafortunadamente",  # es / pt
    "infelizmente",  # pt
    "eingeschränkt", "leider",  # de
    "limité", "malheureusement",  # fr
    "limitato", "purtroppo", "sfortunatamente",  # it
    "sınırlandı", "kısıtlandı", "maalesef", "ne yazık ki",  # tr
    "dibatasi", "sayangnya",  # id
    "ограничен", "к сожалению",  # ru
    "обмежен", "на жаль",  # uk
)  # fmt: skip
# "25 Nov 2026, 14:35 UTC", "25 de nov. de 2026, 14:35 UTC", "25 нояб. 2026 г., 14:35 UTC" ...
_UNTIL = re.compile(
    r"(\d{1,2})\s+(?:de\s+)?([^\W\d_]{3,12})\.?\s+(?:de\s+)?(\d{4})\D{0,8}?(\d{1,2}):(\d{2})\s*\(?UTC", re.IGNORECASE
)
# Month by the first 3 letters of its name in supported languages.
_MONTHS: dict[str, int] = {}
for _number, _names in enumerate(
    (
        ("jan", "ene", "jän", "janv", "gen", "oca", "янв", "січ"),
        ("feb", "fev", "fév", "şub", "фев", "лют"),
        ("mar", "mär", "мар", "бер"),
        ("apr", "abr", "avr", "nis", "апр", "кві"),
        ("may", "mai", "mag", "may", "mei", "мая", "май", "тра"),
        ("jun", "juin", "giu", "haz", "июн", "чер"),
        ("jul", "juil", "lug", "tem", "июл", "лип"),
        ("aug", "ago", "aoû", "ağu", "agu", "авг", "сер"),
        ("sep", "set", "eyl", "сен", "вер"),
        ("oct", "out", "okt", "ott", "eki", "окт", "жов"),
        ("nov", "kas", "ноя", "лис"),
        ("dec", "dic", "dez", "déc", "des", "ara", "дек", "гру"),
    ),
    start=1,
):
    for _name in _names:
        _MONTHS.setdefault(_name[:3], _number)


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class SpamCheck:
    status: SpamStatus
    until: datetime | None = None  # end of the limit, when SpamBot names it
    text: str = ""
    by_ai: bool = False  # the keywords did not recognise the text: the AI read it (spam_ai.py)


def _parse_until(text: str) -> datetime | None:
    match = _UNTIL.search(text)
    if not match:
        return None
    day, month_name, year, hour, minute = match.groups()
    month = _MONTHS.get(month_name.lower()[:3])
    if month is None:
        return None
    try:
        return datetime(int(year), month, int(day), int(hour), int(minute), tzinfo=UTC)
    except ValueError:
        return None


def parse_spambot_reply(text: str) -> SpamCheck:
    lowered = text.lower()
    if any(m in lowered for m in _FREE_MARKERS):
        return SpamCheck(SpamStatus.FREE, None, text)
    if any(m in lowered for m in _BLOCKED_MARKERS):
        return SpamCheck(SpamStatus.BLOCKED, None, text)
    until = _parse_until(text)
    if until is not None or any(m in lowered for m in _LIMITED_MARKERS):  # a date is only given for a limit
        return SpamCheck(SpamStatus.LIMITED, until, text)
    return SpamCheck(SpamStatus.UNKNOWN, None, text)


async def ask_spambot(
    client: TelegramClient, *, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, attempts: int = 10
) -> SpamCheck:
    """Send /start to @SpamBot and parse its reply (waits up to `attempts` seconds)."""
    bot = await client.get_input_entity(SPAMBOT)
    sent = await client.send_message(bot, "/start")
    for _ in range(attempts):
        await sleep(1.0)
        replies = [m for m in await client.get_messages(bot, limit=5, min_id=sent.id) if not m.out and m.message]
        if replies:
            return parse_spambot_reply("\n".join(m.message for m in reversed(replies)))
    return SpamCheck(SpamStatus.UNKNOWN, None, NO_REPLY)


# ---- suspicion bookkeeping (sending / joining) ----


def flood_needs_check(seconds: int | None) -> bool:
    """A FloodWait long enough to be a possible "mute": message @SpamBot right away."""
    settings = get_settings()
    return bool(settings.spam_check_on_flood_wait and seconds and seconds >= settings.spam_check_flood_min_seconds)


def should_ask(account: TgAccount, trigger: str, now: datetime | None = None) -> bool:
    """A FloodWait alone does not re-ask SpamBot if it said "free" a short time ago (suspicions always ask)."""
    if not trigger.endswith(FLOOD_SUFFIX) or account.spam_status != SpamStatus.FREE or account.spam_checked_at is None:
        return True
    recheck = timedelta(hours=get_settings().spam_recheck_after_free_hours)
    return (now or _now()) - account.spam_checked_at >= recheck


def note_error(account: TgAccount, exc: BaseException) -> bool:
    """Count an unexplained BadRequest of a send/join; True when the streak reaches the threshold."""
    if not is_unexplained_bad_request(exc):
        return False
    account.bad_request_streak = (account.bad_request_streak or 0) + 1
    return account.bad_request_streak >= get_settings().spam_suspect_threshold


def note_success(account: TgAccount) -> None:
    account.bad_request_streak = 0


def _pause(account: TgAccount, until: datetime, code: str) -> None:
    account.status = AccountStatus.PAUSED
    if account.paused_until is None or account.paused_until < until:
        account.paused_until = until
    account.last_error = code


def hold_for_check(db: AsyncSession, account: TgAccount, trigger: str, error: BaseException | None = None,
                   now: datetime | None = None) -> None:  # fmt: skip
    """Short pause until the worker asks @SpamBot about the account."""
    now = now or _now()
    _pause(account, now + timedelta(minutes=get_settings().spam_check_hold_minutes), SUSPECTED)
    account_event(db, account.id, AccountEventType.ERROR, code=SUSPECTED, during=trigger,
                  error=str(error)[:200] if error else None)  # fmt: skip


def apply_spam_check(
    db: AsyncSession, account: TgAccount, check: SpamCheck, trigger: str, now: datetime | None = None
) -> bool:
    """Store the SpamBot answer and pause / release the account accordingly. True when a spam pause was lifted:
    the caller then runs `release_waiting` so the sends put off until the end of the pause go now."""
    now = now or _now()
    settings = get_settings()
    account.spam_status = check.status
    account.spam_until = check.until
    account.spam_checked_at = now
    account_event(db, account.id, AccountEventType.SPAM_CHECK, status=check.status.value, trigger=trigger,
                  until=check.until.isoformat() if check.until else None, text=check.text[:300],
                  **({"by_ai": True} if check.by_ai else {}))  # fmt: skip
    if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        return False
    if account.last_error == FROZEN:  # frozen (ADR-065): only Telegram's app config says when that ends
        return False
    if check.status == SpamStatus.BLOCKED:
        # It cannot write anywhere: a long pause (a FloodWait is never shortened). The account is checked again when
        # the pause ends or by the button; SpamBot saying "free" then lifts it.
        until = now + timedelta(days=settings.spam_blocked_pause_days)
        if account.paused_until and account.paused_until > until:
            until = account.paused_until
        if account.status != AccountStatus.PAUSED or account.last_error != TG_BLOCKED:
            account_event(db, account.id, AccountEventType.STATUS_CHANGED, old=account.status.value, new="paused",
                          reason="spambot_blocked")  # fmt: skip
        account.status, account.paused_until, account.last_error = AccountStatus.PAUSED, until, TG_BLOCKED
        return False
    if check.status == SpamStatus.LIMITED:
        # SpamBot's date wins over a pause we guessed (spam hold, 24 h after PeerFlood); no date -> default pause.
        # A pause Telegram asked for (FloodWait) is never shortened.
        until = check.until if check.until and check.until > now else now + timedelta(hours=settings.spam_pause_hours)
        guessed = account.last_error in _SPAM_PAUSES or account.status != AccountStatus.PAUSED
        if not guessed and account.paused_until and account.paused_until > until:
            until = account.paused_until
        account.status, account.paused_until, account.last_error = AccountStatus.PAUSED, until, BLOCKED
        return False
    if check.status == SpamStatus.FREE:
        note_success(account)
        # A pause for spam (suspicion, a confirmed block, our 24 h guess after PeerFlood / UserRestricted) ends when
        # SpamBot says the account is free (ADR-019).
        if account.status == AccountStatus.PAUSED and account.last_error in _SPAM_PAUSES:
            account_event(db, account.id, AccountEventType.STATUS_CHANGED, old="paused", new="active",
                          reason="spambot_free", cause=account.last_error)  # fmt: skip
            account.status, account.paused_until, account.last_error = AccountStatus.ACTIVE, None, None
            return True
        elif (
            trigger.endswith(FLOOD_SUFFIX)
            and account.status == AccountStatus.PAUSED
            and account.last_error == "FLOOD_WAIT"
            and account.paused_until
        ):
            # The FloodWait may have been a "mute" lifted by messaging SpamBot: retry soon instead of waiting it out.
            # A real FloodWait comes back from Telegram and pauses the account again.
            retry = now + timedelta(minutes=settings.spam_flood_retry_minutes)
            account.paused_until = min(account.paused_until, retry)
        return False
    # No clear answer: keep a longer precautionary pause if the account was held on suspicion.
    if account.last_error == SUSPECTED:
        _pause(account, now + timedelta(hours=settings.spam_unknown_pause_hours), SUSPECTED)
    return False


async def release_waiting(db: AsyncSession, account_id: int, now: datetime | None = None) -> None:
    """The account's pause ended early: sends put off until its end and its waiting joins are due now (the planner
    and the joiner pick them up on the next tick; a join still keeps its interval)."""
    now = now or _now()
    await db.execute(
        update(Publication)
        .where(
            Publication.account_id == account_id,
            Publication.status == PublicationStatus.RETRY,
            Publication.error_code.in_(PAUSE_CODES),
            Publication.scheduled_at > now,
        )
        .values(scheduled_at=now)
    )
    await db.execute(
        update(JoinItem)
        .where(
            JoinItem.account_id == account_id,
            JoinItem.status == JoinItemStatus.PENDING,
            JoinItem.scheduled_at > now,
        )
        .values(scheduled_at=now)
    )
