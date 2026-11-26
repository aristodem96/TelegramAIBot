"""Connecting Telegram accounts: .session upload, phone login (code + 2FA), status/Premium refresh."""

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon import errors as tg_errors
from telethon.tl.types import User as TgUser

from app.core import crypto
from app.models import TgAccount
from app.models.enums import AccountEventType, AccountStatus, LimitKind
from app.services.billing.limits import check_limit
from app.services.events import account_event, audit
from app.services.telegram import account_card, freeze
from app.services.telegram.client import (
    DeviceInfo,
    ProxyConfig,
    build_client,
    client_for_account,
    decrypt_proxy,
    encrypt_proxy,
)
from app.services.telegram.country import LoginPlace, fetch_login_place, phone_country, store_login_place
from app.services.telegram.login_store import LoginStore, PendingLogin
from app.services.telegram.premium import track_premium
from app.services.telegram.sessions import parse_session_json, session_file_to_string
from app.services.telegram.spam import release_waiting

log = logging.getLogger(__name__)


class AccountError(Exception):
    """Error with a message that can be shown to the user."""


class PasswordRequired(AccountError):
    def __init__(self) -> None:
        super().__init__("Account has two-step verification: password required")


# Errors meaning the session is permanently unusable.
DEAD_SESSION_ERRORS = (
    tg_errors.AuthKeyUnregisteredError,
    tg_errors.SessionRevokedError,
    tg_errors.SessionExpiredError,
    tg_errors.UserDeactivatedError,
    tg_errors.UserDeactivatedBanError,
    tg_errors.AuthKeyDuplicatedError,
)


# `TgAccount.last_error` markers of what the administration did (docs/modules/admin.md, 7.4b).
ADMIN_DISABLED = "ADMIN_DISABLED"  # switched off by an admin: the owner cannot switch it back on
ADMIN_PAUSE = "ADMIN_PAUSE"  # paused by an admin until `paused_until`
NO_CONNECTION = "NO_CONNECTION"  # the worker cannot reach Telegram for this account (its proxy?); cleared on success


def _now() -> datetime:
    return datetime.now(UTC)


async def _fetch_me(client: TelegramClient) -> TgUser:
    if not await client.is_user_authorized():
        raise AccountError("Session is not authorized (logged out or never logged in)")
    me = await client.get_me()
    if me is None or me.bot:
        raise AccountError("Session belongs to a bot, a user account is required")
    return me


async def _save_account(
    db: AsyncSession,
    user_id: int,
    me: TgUser,
    session: str,
    api_id: int | None,
    api_hash: str | None,
    proxy: ProxyConfig | None,
    source: str,
    device: DeviceInfo | None = None,
    frozen: freeze.FreezeInfo | None = None,
) -> TgAccount:
    account = await db.scalar(select(TgAccount).where(TgAccount.user_id == user_id, TgAccount.tg_user_id == me.id))
    is_new = account is None
    if account is None:
        await check_limit(db, user_id, LimitKind.ACCOUNTS)  # a reconnect of a known account is free
        account = TgAccount(user_id=user_id, tg_user_id=me.id)
        db.add(account)

    premium_before = account.is_premium
    account.phone = me.phone
    account.phone_country = phone_country(me.phone)
    account.username = me.username
    account.first_name = me.first_name
    account.last_name = me.last_name or None
    track_premium(account, bool(me.premium), _now())
    account.api_id = api_id
    account.api_hash_enc = crypto.encrypt(api_hash) if api_hash else None
    account.session_enc = crypto.encrypt(session)
    account.proxy_enc = encrypt_proxy(proxy)
    account.device = device.model_dump(exclude_none=True) if device else None
    account.status = AccountStatus.ACTIVE
    account.paused_until = None
    account.last_error = None
    account.frozen_since = account.frozen_until = account.freeze_appeal_url = None  # read again below
    account.last_connected_at = _now()
    await db.flush()

    account_event(db, account.id, AccountEventType.CONNECTED, source=source, reconnected=not is_new)
    if frozen is not None and frozen.frozen:  # connected already frozen (ADR-065): shown at once, not after a send
        freeze.mark(db, account, during="connect", code="APP_CONFIG", info=frozen)
    if not is_new and premium_before != account.is_premium:
        account_event(db, account.id, AccountEventType.PREMIUM_CHANGED, is_premium=account.is_premium)
    audit(db, user_id, "account.connect", "tg_account", account.id, source=source, tg_user_id=me.id)
    await db.commit()
    return account


async def _freeze_state(client: TelegramClient) -> freeze.FreezeInfo | None:
    """Is the account frozen (ADR-065)? None when the app config could not be read: nothing is concluded."""
    try:
        return await freeze.read(client)
    except Exception as exc:  # noqa: BLE001 - never blocks connecting the account
        log.info("Freeze state not read on connecting: %s", exc)
        return None


async def connect_string_session(
    db: AsyncSession,
    user_id: int,
    session: str,
    api_id: int | None = None,
    api_hash: str | None = None,
    proxy: ProxyConfig | None = None,
    json_data: bytes | None = None,
) -> TgAccount:
    """Connect an account from a StringSession, optionally with the `.json` that came with the `.session` file
    (app_id/app_hash + device identity). Credentials priority: explicit arguments > .json > service defaults."""
    meta = parse_session_json(json_data) if json_data else None
    if meta:
        api_id = api_id or meta.api_id
        api_hash = api_hash or meta.api_hash
    device = meta.device if meta else None
    client = build_client(session, api_id, api_hash, proxy, device)
    try:
        await client.connect()
        me = await _fetch_me(client)
        frozen = await _freeze_state(client)
        session = client.session.save()  # may contain updated DC info
    except DEAD_SESSION_ERRORS as exc:
        raise AccountError(f"Session is dead: {type(exc).__name__}") from exc
    finally:
        await client.disconnect()
    source = "session_file+json" if meta else "session_file"
    return await _save_account(db, user_id, me, session, api_id, api_hash, proxy, source, device, frozen)


async def connect_session_file(
    db: AsyncSession,
    user_id: int,
    data: bytes,
    api_id: int | None = None,
    api_hash: str | None = None,
    proxy: ProxyConfig | None = None,
    json_data: bytes | None = None,
) -> TgAccount:
    """Import a Telethon .session, optionally with its .json."""
    session = session_file_to_string(data)
    return await connect_string_session(db, user_id, session, api_id, api_hash, proxy, json_data)


async def start_login(
    store: LoginStore,
    user_id: int,
    phone: str,
    api_id: int | None = None,
    api_hash: str | None = None,
    proxy: ProxyConfig | None = None,
) -> str:
    """Send login code to the phone. Returns login_id for complete_login()."""
    client = build_client(None, api_id, api_hash, proxy)
    try:
        await client.connect()
        sent = await client.send_code_request(phone)
        session = client.session.save()
    except tg_errors.PhoneNumberInvalidError as exc:
        raise AccountError("Invalid phone number") from exc
    except tg_errors.PhoneNumberBannedError as exc:
        raise AccountError("Phone number is banned by Telegram") from exc
    except tg_errors.FloodWaitError as exc:
        raise AccountError(f"Too many attempts, retry in {exc.seconds} s") from exc
    finally:
        await client.disconnect()

    pending = PendingLogin(
        user_id=user_id,
        phone=phone,
        phone_code_hash=sent.phone_code_hash,
        session=session,
        api_id=api_id,
        api_hash=api_hash,
        proxy_enc=encrypt_proxy(proxy),
    )
    return await store.save(pending)


async def complete_login(
    db: AsyncSession,
    store: LoginStore,
    login_id: str,
    code: str | None = None,
    password: str | None = None,
    expected_user_id: int | None = None,
) -> TgAccount:
    """Finish phone login. Raises PasswordRequired when 2FA password is needed (call again with password).

    The 2FA password is used once and never stored.
    """
    pending = await store.get(login_id)
    if pending is None or (expected_user_id is not None and pending.user_id != expected_user_id):
        raise AccountError("Login expired, request a new code")

    proxy = decrypt_proxy(pending.proxy_enc)
    client = build_client(pending.session, pending.api_id, pending.api_hash, proxy)
    try:
        await client.connect()
        if not pending.password_required:
            if not code:
                raise AccountError("Code required")
            try:
                await client.sign_in(pending.phone, code, phone_code_hash=pending.phone_code_hash)
            except tg_errors.SessionPasswordNeededError:
                pending.password_required = True
                pending.session = client.session.save()
                await store.save(pending, login_id)
                raise PasswordRequired() from None
        else:
            if not password:
                raise PasswordRequired()
            await client.sign_in(password=password)
        me = await _fetch_me(client)
        frozen = await _freeze_state(client)
        session = client.session.save()
    except tg_errors.PhoneCodeInvalidError as exc:
        raise AccountError("Invalid code") from exc
    except tg_errors.PhoneCodeExpiredError as exc:
        await store.delete(login_id)
        raise AccountError("Code expired, request a new one") from exc
    except tg_errors.PasswordHashInvalidError as exc:
        raise AccountError("Invalid 2FA password") from exc
    except tg_errors.FloodWaitError as exc:
        raise AccountError(f"Too many attempts, retry in {exc.seconds} s") from exc
    finally:
        await client.disconnect()

    await store.delete(login_id)
    return await _save_account(
        db, pending.user_id, me, session, pending.api_id, pending.api_hash, proxy, source="phone_login", frozen=frozen
    )


async def refresh_account(db: AsyncSession, account: TgAccount, client: TelegramClient | None = None) -> TgAccount:
    """Verify the session is alive, update profile and Premium flag. Without `client` a temporary one is connected;
    the worker passes the pool's connection (a second connection with the same session is best avoided)."""
    own_client = client is None
    client = client or client_for_account(account)
    try:
        if own_client:
            await client.connect()
        me = await _fetch_me(client)
        place = await fetch_login_place(client)
        await account_card.refresh_card(client, account, me)
    except (*DEAD_SESSION_ERRORS, AccountError) as exc:
        reason = str(exc) or type(exc).__name__
        if account.status != AccountStatus.DEAD:
            account_event(
                db, account.id, AccountEventType.STATUS_CHANGED, old=account.status, new="dead", reason=reason
            )
        account.status = AccountStatus.DEAD
        account.last_error = reason
        await db.commit()
        return account
    finally:
        if own_client:
            await client.disconnect()

    apply_profile(db, account, me, place)
    await db.commit()
    return account


def apply_profile(db: AsyncSession, account: TgAccount, me: TgUser, place: LoginPlace | None) -> None:
    """What a live session tells about the account: name, @username, Premium, phone country, where it logs in from.
    The same for the "Refresh" button and the periodic sync."""
    now = _now()
    if bool(me.premium) != account.is_premium:
        account_event(db, account.id, AccountEventType.PREMIUM_CHANGED, is_premium=bool(me.premium))
    track_premium(account, bool(me.premium), now)
    account.username = me.username
    account.first_name = me.first_name
    account.last_name = me.last_name or None
    account.phone_country = phone_country(me.phone or account.phone)
    store_login_place(account, place)
    account.last_connected_at = now


async def deactivate_account(db: AsyncSession, account: TgAccount, actor_user_id: int) -> TgAccount:
    """Stop using the account without deleting it: campaigns, interaction and sync skip it, data and session stay.
    A dead account cannot be switched off (it is already unusable). Caller commits."""
    if account.status == AccountStatus.DEAD:
        raise AccountError("The account session is dead")
    if account.status != AccountStatus.DISCONNECTED:
        account_event(
            db, account.id, AccountEventType.STATUS_CHANGED, old=account.status, new="disconnected", reason="manual"
        )
        account.status = AccountStatus.DISCONNECTED
        account.paused_until = None
        audit(db, actor_user_id, "account.deactivate", "tg_account", account.id)
    return account


def activate_account(db: AsyncSession, account: TgAccount, actor_user_id: int) -> TgAccount:
    """Switch a manually disconnected account back on (the session is not checked here: see `reactivate_account`)."""
    if account.status != AccountStatus.DISCONNECTED:
        raise AccountError("The account is not disconnected")
    if account.last_error == ADMIN_DISABLED:
        raise AccountError("The account is switched off by the administration")
    account_event(db, account.id, AccountEventType.STATUS_CHANGED, old="disconnected", new="active", reason="manual")
    account.status, account.last_error = AccountStatus.ACTIVE, None
    audit(db, actor_user_id, "account.reactivate", "tg_account", account.id)
    return account


async def resume_account(db: AsyncSession, account: TgAccount, actor_user_id: int) -> TgAccount:
    """End an automatic pause early at the owner's decision (FloodWait, PeerFlood, a spam hold or block): e.g. after
    PeerFlood @SpamBot says the account is free. Sends and joins that waited for the end of the pause go now.
    A pause set by the administration stays (`ADMIN_PAUSE`). If Telegram still limits the account, the next send
    pauses it again."""
    if account.status != AccountStatus.PAUSED:
        raise AccountError("The account is not paused")
    if account.last_error == ADMIN_PAUSE:
        raise AccountError("The account is paused by the administration")
    if account.last_error == "FROZEN":  # ADR-065: Telegram would refuse every send; "Refresh" tells an unfreeze
        raise AccountError("The account is frozen by Telegram")
    account_event(db, account.id, AccountEventType.STATUS_CHANGED, old="paused", new="active", reason="manual",
                  cause=account.last_error)  # fmt: skip
    account.status, account.paused_until, account.last_error = AccountStatus.ACTIVE, None, None
    account.bad_request_streak = 0
    audit(db, actor_user_id, "account.resume", "tg_account", account.id)
    await release_waiting(db, account.id)
    return account


async def reactivate_account(db: AsyncSession, account: TgAccount, actor_user_id: int) -> TgAccount:
    """Switch the account on and check that its session is still alive (`refresh_account` marks it DEAD if not).
    Commits."""
    activate_account(db, account, actor_user_id)
    await db.commit()
    return await refresh_account(db, account)


async def disconnect_account(db: AsyncSession, account: TgAccount, actor_user_id: int, log_out: bool = False) -> None:
    """Delete the account from the service (its campaign / interaction memberships go too); optionally log the
    Telegram session out."""
    if log_out:
        client = client_for_account(account)
        try:
            await client.connect()
            await client.log_out()
        except DEAD_SESSION_ERRORS:
            pass
        finally:
            await client.disconnect()
        if account.backup_session_enc:  # the backup would stay a working login of an account the user logged out
            backup = build_client(
                crypto.decrypt(account.backup_session_enc),
                account.api_id,
                crypto.decrypt(account.api_hash_enc) if account.api_hash_enc else None,
                decrypt_proxy(account.proxy_enc),
                DeviceInfo(**account.device) if account.device else None,
            )
            try:
                await backup.connect()
                await backup.log_out()
            except Exception:  # noqa: BLE001 - best effort: the main session is already logged out
                log.info("Backup session of account %s not logged out", account.id)
            finally:
                await backup.disconnect()
    audit(db, actor_user_id, "account.disconnect", "tg_account", account.id, log_out=log_out)
    await db.delete(account)
    await db.commit()
