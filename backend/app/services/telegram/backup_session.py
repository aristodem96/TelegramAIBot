"""The backup session of an account (ADR-043): a second authorization of the same Telegram account, with its own auth
key, made from the main session and kept unused until the main one dies.

How it is made: a new, unauthorized client asks for a QR login token; the MAIN session accepts that token (as the
phone of a QR login does); the new client finishes the login. No code, no password. Verified live on 2026-11-14.

Rules that keep it safe:
- The backup is never connected while the main session is alive, except for a short check with its OWN key
  (one key - one IP only matters per key).
- Telegram marks the new authorization `unconfirmed`, shows the owner "is it you?" and ends it when nobody confirms.
  Confirming is possible only from a main session older than 24 hours (`FRESH_RESET_AUTHORISATION_FORBIDDEN` before
  that), so a backup is made ONLY when the main session is old enough, and confirmed at once; a younger main session
  gets its backup automatically when it turns a day old.
- A backup that Telegram ended is recorded as lost (an event, a reason), never silently kept."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon import errors as tg_errors
from telethon.tl.functions.account import (
    ChangeAuthorizationSettingsRequest,
    GetAuthorizationsRequest,
    ResetAuthorizationRequest,
)
from telethon.tl.functions.auth import AcceptLoginTokenRequest

from app.core import crypto
from app.models import TgAccount
from app.models.enums import AccountEventType, AccountStatus
from app.services.events import account_event
from app.services.telegram.accounts import ADMIN_DISABLED, ADMIN_PAUSE, DEAD_SESSION_ERRORS
from app.services.telegram.client import DeviceInfo, build_client, decrypt_proxy

log = logging.getLogger(__name__)

QR_WAIT_SECONDS = 40  # the new client waits this long for the main session to accept the token
CHECK_EVERY = timedelta(hours=24)
UNCONFIRMED_RETRY = timedelta(minutes=15)  # an unconfirmed backup is at risk: confirming is retried often
MIN_MAIN_AGE = timedelta(hours=24, minutes=5)  # Telegram lets a session older than a day confirm others
RECREATE_MIN_AGE = timedelta(days=3)  # a lost backup is made again by itself only when the last one lived this long
FAILOVER_PER_TICK = 20
CHECKS_PER_TICK = 10


class BackupError(Exception):
    """A backup session could not be made or used; `code` is shown to the user. `retry_after`: seconds after which
    making it can work (MAIN_TOO_YOUNG)."""

    def __init__(self, code: str, text: str = "", retry_after: int | None = None) -> None:
        super().__init__(text or code)
        self.code = code
        self.text = text or code
        self.retry_after = retry_after


def _now() -> datetime:
    return datetime.now(UTC)


def _client(account: TgAccount, session: str | None) -> TelegramClient:
    """A client with the account's own api credentials, proxy and device fingerprint (the backup looks like the same
    app on the same device as the main session)."""
    return build_client(
        session,
        account.api_id,
        crypto.decrypt(account.api_hash_enc) if account.api_hash_enc else None,
        decrypt_proxy(account.proxy_enc),
        DeviceInfo(**account.device) if account.device else None,
    )


def has_backup(account: TgAccount) -> bool:
    return bool(account.backup_session_enc)


def clear_backup(account: TgAccount, error: str | None = None, *, keep_created: bool = False) -> None:
    """Forget the backup. `keep_created`: a lost backup keeps its creation time, to know how long it lived."""
    account.backup_session_enc = None
    account.backup_auth_hash = None
    if not keep_created:
        account.backup_created_at = None
    account.backup_confirmed = False
    account.backup_error = error


async def confirm(main: TelegramClient, auth_hash: int) -> bool:
    """Confirm the new authorization from the main session. False while the main session is younger than 24 hours."""
    try:
        await main(ChangeAuthorizationSettingsRequest(hash=auth_hash, confirmed=True))
    except tg_errors.FreshResetAuthorisationForbiddenError:
        return False
    except tg_errors.FloodWaitError:
        raise
    except tg_errors.RPCError as exc:
        log.info("Backup session not confirmed: %s", exc)
        return False
    return True


async def end_in_telegram(main: TelegramClient, auth_hash: int | None) -> bool:
    """End an authorization (an old backup) from the main session. Best effort: True when Telegram ended it."""
    if not auth_hash:
        return False
    try:
        await main(ResetAuthorizationRequest(hash=auth_hash))
    except tg_errors.FloodWaitError:
        raise
    except tg_errors.RPCError as exc:  # already gone, or the main session is too new: nothing more to do
        log.info("Backup authorization %s not ended: %s", auth_hash, exc)
        return False
    return True


async def main_session_age(main: TelegramClient) -> timedelta | None:
    """How old the main session is (Telegram's creation time of the current authorization); None when unknown."""
    try:
        response = await main(GetAuthorizationsRequest())
    except tg_errors.FloodWaitError:
        raise
    except tg_errors.RPCError:
        return None
    current = next((a for a in response.authorizations if getattr(a, "current", False)), None)
    created = getattr(current, "date_created", None)
    if created is None:
        return None
    return _now() - (created if created.tzinfo else created.replace(tzinfo=UTC))


async def create_backup(db: AsyncSession, main: TelegramClient, account: TgAccount) -> bool:
    """Make a backup session of the account with its connected main client and store it (a previous backup is ended).
    Returns whether the new session is confirmed (it is, unless Telegram refused). `BackupError("MAIN_TOO_YOUNG")`
    when the main session is not old enough to confirm it: an unconfirmed backup would be ended. FloodWait and
    dead-session errors propagate; commits."""
    age = await main_session_age(main)
    if age is not None and age < MIN_MAIN_AGE:
        wait = int((MIN_MAIN_AGE - age).total_seconds()) + 60
        raise BackupError("MAIN_TOO_YOUNG", "The main session is younger than a day", retry_after=wait)
    new = _client(account, None)
    await new.connect()
    try:
        qr = await new.qr_login()
        # Telethon's `wait` hears the "login token accepted" update only from the moment it runs, so it is started
        # BEFORE the main session accepts the token (a call in between made it miss the update and time out).
        waiter = asyncio.ensure_future(qr.wait(timeout=QR_WAIT_SECONDS))
        await asyncio.sleep(0.2)
        try:
            accepted = await main(AcceptLoginTokenRequest(token=qr.token))
        except (
            tg_errors.AuthTokenExpiredError,
            tg_errors.AuthTokenInvalidError,
            tg_errors.AuthTokenAlreadyAcceptedError,
        ) as exc:
            waiter.cancel()
            raise BackupError("TOKEN_REJECTED", type(exc).__name__) from exc
        except BaseException:
            waiter.cancel()
            raise
        auth_hash = int(accepted.hash)
        try:
            user = await waiter
        except TimeoutError as exc:
            raise BackupError("QR_TIMEOUT", "The new session did not finish its login in time") from exc
        except tg_errors.SessionPasswordNeededError as exc:  # not expected for an accepted token
            raise BackupError("PASSWORD_NEEDED", "Telegram asked for the 2FA password") from exc
        if user.id != account.tg_user_id:
            raise BackupError("WRONG_ACCOUNT", "The new session belongs to another account")
        confirmed = await confirm(main, auth_hash)  # only after the login is done
        session = new.session.save()
    finally:
        await new.disconnect()
    old_hash = account.backup_auth_hash
    account.backup_session_enc = crypto.encrypt(session)
    account.backup_auth_hash = auth_hash
    account.backup_created_at = account.backup_checked_at = _now()
    account.backup_confirmed = confirmed
    account.backup_error = None
    account_event(db, account.id, AccountEventType.BACKUP_CREATED, confirmed=confirmed)
    await db.commit()
    await end_in_telegram(main, old_hash)  # the replaced backup, if there was one
    return confirmed


async def check_backup(db: AsyncSession, account: TgAccount, main: TelegramClient | None = None) -> bool:
    """Is the backup alive: a short connection with its own key. A session Telegram refuses is recorded as lost
    (returns False). A network problem is not a verdict (returns True, nothing changes). With `main` (alive), also
    tries to confirm an unconfirmed backup. Commits."""
    if not account.backup_session_enc:
        return False
    client = _client(account, crypto.decrypt(account.backup_session_enc))
    try:
        await client.connect()
        me = await client.get_me()
        if me is None or me.id != account.tg_user_id:
            raise tg_errors.AuthKeyUnregisteredError(request=None)
        fresh = client.session.save()  # the data center may have changed
    except DEAD_SESSION_ERRORS as exc:
        lost(db, account, type(exc).__name__)
        await db.commit()
        return False
    except (ConnectionError, OSError, TimeoutError, tg_errors.FloodWaitError) as exc:
        log.info("Backup of account %s not checked: %s", account.id, exc)
        return True
    finally:
        await client.disconnect()
    account.backup_checked_at = _now()
    account.backup_error = None
    if fresh != crypto.decrypt(account.backup_session_enc):
        account.backup_session_enc = crypto.encrypt(fresh)
    if main is not None and not account.backup_confirmed and account.backup_auth_hash:
        account.backup_confirmed = await confirm(main, account.backup_auth_hash)
    await db.commit()
    return True


def lost(db: AsyncSession, account: TgAccount, reason: str) -> None:
    """The backup is gone (Telegram ended it, or the account itself): record it. Caller commits."""
    clear_backup(account, reason, keep_created=True)
    account_event(db, account.id, AccountEventType.BACKUP_LOST, reason=reason)


async def failover(db: AsyncSession, account: TgAccount) -> bool:
    """The main session is dead: connect with the backup and, when Telegram accepts it, make it the main session.
    The backup is used up either way (a dead one is recorded as lost). A network error propagates: it is retried.
    Commits. Returns True when the account works again."""
    if not account.backup_session_enc:
        return False
    client = _client(account, crypto.decrypt(account.backup_session_enc))
    try:
        await client.connect()
        me = await client.get_me()
        if me is None or me.id != account.tg_user_id:
            raise tg_errors.AuthKeyUnregisteredError(request=None)
        session = client.session.save()
    except DEAD_SESSION_ERRORS as exc:  # the account itself is gone (banned / deleted), or both sessions were ended
        lost(db, account, type(exc).__name__)
        await db.commit()
        return False
    finally:
        await client.disconnect()
    reason = account.last_error
    account.session_enc = crypto.encrypt(session)
    clear_backup(account)
    account_event(db, account.id, AccountEventType.STATUS_CHANGED, old=account.status, new="active", reason="failover")
    account_event(db, account.id, AccountEventType.SESSION_FAILOVER, reason=reason)
    account.status, account.last_error, account.paused_until = AccountStatus.ACTIVE, None, None
    await db.commit()
    return True


# ---- what the worker should do now ----


async def due_failovers(db: AsyncSession, limit: int = FAILOVER_PER_TICK) -> list[int]:
    """Dead accounts that have a backup session (an account an admin switched off is not touched)."""
    rows = await db.scalars(
        select(TgAccount.id)
        .where(TgAccount.status == AccountStatus.DEAD, TgAccount.backup_session_enc.is_not(None))
        .order_by(TgAccount.id)
        .limit(limit)
    )
    return list(rows)


async def due_checks(db: AsyncSession, now: datetime | None = None, limit: int = CHECKS_PER_TICK) -> list[int]:
    """Working accounts whose backup was not looked at for a day (an unconfirmed one: for a quarter of an hour)."""
    now = now or _now()
    rows = await db.scalars(
        select(TgAccount.id)
        .where(
            TgAccount.status.in_([AccountStatus.ACTIVE, AccountStatus.PAUSED]),
            TgAccount.backup_session_enc.is_not(None),
            (TgAccount.backup_checked_at.is_(None))
            | (TgAccount.backup_checked_at < now - CHECK_EVERY)
            | (TgAccount.backup_confirmed.is_(False) & (TgAccount.backup_checked_at < now - UNCONFIRMED_RETRY)),
            ~TgAccount.last_error.in_([ADMIN_DISABLED, ADMIN_PAUSE]) | TgAccount.last_error.is_(None),
        )
        .order_by(TgAccount.backup_checked_at.asc().nulls_first())
        .limit(limit)
    )
    return list(rows)


def may_recreate(account: TgAccount, now: datetime | None = None) -> bool:
    """A lost backup is made again by itself only if the previous one lived long enough: every new session sends the
    owner a "new login" notice, and one that Telegram keeps ending would otherwise repeat it daily."""
    now = now or _now()
    return account.backup_created_at is None or now - account.backup_created_at >= RECREATE_MIN_AGE
