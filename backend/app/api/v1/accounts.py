import asyncio
import base64
import hashlib
import json
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, Db, Paging, get_login_store, get_owned_or_404, get_throttle
from app.api.errors import ApiError
from app.api.queue import Queue, get_queue
from app.core import crypto
from app.core.config import get_settings
from app.models import AccountChat, AccountImportBatch, TgAccount, User
from app.models.enums import AccountEventType, AccountStatus, ImportItemStatus, LimitKind
from app.schemas.accounts import (
    AccountDetailOut,
    AccountHealthOut,
    AccountOut,
    AccountUpdate,
    ActionRequest,
    ActionResult,
    ActionSkipped,
    CountryCount,
    EventOut,
    ImportBatchOut,
    ImportItemOut,
    ImportOptions,
    LimitsUpdate,
    LoginComplete,
    LoginStart,
    LoginStarted,
    PhotosClearRequest,
    PrivacyRequest,
    ProxyCheckOut,
    ProxyCheckRequest,
    ProxyIn,
    ProxyOut,
)
from app.schemas.common import Page
from app.schemas.jobs import JobRef
from app.services import events as event_service
from app.services.auth import Throttle
from app.services.billing.limits import check_limit
from app.services.health import snapshots as health
from app.services.telegram import accounts as acc
from app.services.telegram import backup_session
from app.services.telegram import imports as import_service
from app.services.telegram import proxy_check as proxy_check_service
from app.services.telegram.accounts import AccountError
from app.services.telegram.client import (
    ProxyConfig,
    TelegramConfigError,
    decrypt_proxy,
    encrypt_proxy,
    normalize_mtproto_secret,
)
from app.services.telegram.country import country_counts, country_filter
from app.services.telegram.imports import Upload
from app.services.telegram.login_store import LoginStore

router = APIRouter(prefix="/accounts", tags=["accounts"])

# Phone country of the account (ADR-033): ISO code, or `none` for accounts whose country is unknown.
CountryParam = Annotated[str | None, Query(pattern="^([A-Za-z]{2}|none)$", description="ISO code or `none`")]

LOGIN_STARTS_PER_HOUR = 10
BACKUP_STAGGER_SECONDS = 20  # between two backup sessions made one after another
LOG_OUT_MAX = 10  # deleting with a Telegram log-out connects to each account: keep the request short
_PHONE = re.compile(r"^\+?\d{7,15}$")


# ---- output ----


def _chats_count():
    return (
        select(func.count())
        .where(AccountChat.account_id == TgAccount.id, AccountChat.is_member.is_(True))
        .scalar_subquery()
    )


def _to_out(account: TgAccount, chats_count: int) -> AccountOut:
    return AccountOut.model_validate(
        {
            **{name: getattr(account, name) for name in AccountOut.model_fields if hasattr(account, name)},
            "has_own_api": account.api_id is not None and account.api_hash_enc is not None,
            "has_proxy": account.proxy_enc is not None,
            "has_backup_session": account.backup_session_enc is not None,
            "backup_ready_at": backup_session.ready_at(account) if backup_session.needs_new_backup(account) else None,
            "pays_via_backup": backup_session.pays_via_backup(account),
            "payment_ready": backup_session.payment_ready(account),
            "chats_count": chats_count,
            "health_rating": health.effective(account)[0],  # a block found since the snapshot lowers it at once
        }
    )


async def _outs(db: AsyncSession, accounts: list[TgAccount]) -> list[AccountOut]:
    if not accounts:
        return []
    rows = await db.execute(
        select(AccountChat.account_id, func.count())
        .where(AccountChat.account_id.in_([a.id for a in accounts]), AccountChat.is_member.is_(True))
        .group_by(AccountChat.account_id)
    )
    counts = dict(rows.all())
    return [_to_out(a, counts.get(a.id, 0)) for a in accounts]


def _avatar_url(data: bytes | None) -> str | None:
    return f"data:image/jpeg;base64,{base64.b64encode(data).decode()}" if data else None


def _detail(account: TgAccount, chats_count: int) -> AccountDetailOut:
    proxy = decrypt_proxy(account.proxy_enc)
    lang = (account.device or {}).get("lang_code")
    return AccountDetailOut.model_validate(
        {
            **_to_out(account, chats_count).model_dump(),
            "api_id": account.api_id,
            "proxy": ProxyOut(type=proxy.type, host=proxy.host, port=proxy.port, has_auth=bool(proxy.username))
            if proxy
            else None,
            "lang_code": lang if isinstance(lang, str) else None,
            "avatar": _avatar_url(account.avatar),
        }
    )


def _batch_out(batch: AccountImportBatch) -> ImportBatchOut:
    count = {s: sum(1 for i in batch.items if i.status == s) for s in ImportItemStatus}
    return ImportBatchOut(
        id=batch.id,
        created_at=batch.created_at,
        total=len(batch.items),
        pending=count[ImportItemStatus.PENDING],
        done=count[ImportItemStatus.DONE],
        failed=count[ImportItemStatus.FAILED],
        finished=count[ImportItemStatus.PENDING] == 0,
        items=[ImportItemOut.model_validate(i) for i in batch.items],
    )


# ---- input helpers ----


def _proxy_config(new: ProxyIn, existing: ProxyConfig | None = None) -> ProxyConfig:
    """The stored proxy for the form value; secrets that were not sent are kept from `existing` (never shown)."""
    password, secret = new.password, new.secret
    if existing is not None and existing.type == new.type and existing.host == new.host:
        if password is None and new.username and new.username == existing.username:
            password = existing.password
        if secret is None:
            secret = existing.secret
    if new.type == "mtproto" and not secret:
        raise ApiError(422, "PROXY_SECRET_REQUIRED", "An MTProto proxy needs a secret")
    if new.type == "mtproto" and secret:
        try:
            secret = normalize_mtproto_secret(secret)  # hex, `dd` / `ee` hex or base64: stored as hex
        except ValueError as exc:
            raise ApiError(422, "PROXY_SECRET_INVALID", "The MTProto secret is not valid") from exc
    return ProxyConfig(
        type=new.type,
        host=new.host.strip(),
        port=new.port,
        username=new.username or None,
        password=password or None,
        secret=secret if new.type == "mtproto" else None,
    )


async def _public_proxy(new: ProxyIn, existing: ProxyConfig | None = None) -> ProxyConfig:
    """`_proxy_config` for a proxy the service will connect through (connect, import, edit, check): its address must be
    on the public internet, never the server's own network (localhost, the database, other containers, the cloud's
    metadata address). 422 `PROXY_HOST_INVALID`."""
    config = _proxy_config(new, existing)
    if not await asyncio.to_thread(proxy_check_service.public_host, config.host):
        raise ApiError(422, "PROXY_HOST_INVALID", "The proxy address is not on the public internet")
    return config


def _check_own_api(api_id: int | None, api_hash: str | None) -> None:
    if (api_id is None) != (api_hash is None):
        raise ApiError(422, "API_CREDENTIALS_INCOMPLETE", "Give both api_id and api_hash, or neither")


async def _owned_accounts(db: AsyncSession, user: User, ids: list[int]) -> dict[int, TgAccount]:
    rows = await db.scalars(select(TgAccount).where(TgAccount.id.in_(ids), TgAccount.user_id == user.id))
    return {a.id: a for a in rows}


# ---- list ----


@router.get("")
async def list_accounts(
    user: CurrentUser,
    db: Db,
    paging: Paging,
    status: Annotated[AccountStatus | None, Query()] = None,
    premium: Annotated[bool | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=64, description="Search in name, username, phone and the note")] = None,
    country: CountryParam = None,
    premium_expiring: Annotated[bool, Query(description="Premium ends within a few days (the given end)")] = False,
    sort: Annotated[Literal["id", "health"], Query(description="health: the weakest health rating first")] = "id",
) -> Page[AccountOut]:
    where = [TgAccount.user_id == user.id]
    if premium_expiring:
        soon = datetime.now(UTC) + timedelta(days=get_settings().premium_expiring_days)
        where += [TgAccount.is_premium.is_(True), TgAccount.premium_until.is_not(None), TgAccount.premium_until <= soon]
    if country:
        where.append(country_filter(country))
    if status is not None:
        where.append(TgAccount.status == status)
    if premium is not None:
        where.append(TgAccount.is_premium.is_(premium))
    if q and q.strip():
        needle = q.strip().lower()
        where.append(
            or_(
                *(
                    func.lower(col).contains(needle, autoescape=True)
                    for col in (TgAccount.username, TgAccount.first_name, TgAccount.phone, TgAccount.note)
                )
            )
        )
    total = await db.scalar(select(func.count()).select_from(TgAccount).where(*where)) or 0
    rows = await db.execute(
        select(TgAccount, _chats_count())
        .where(*where)
        .order_by(
            *((TgAccount.health_rating.asc().nulls_last(),) if sort == "health" else ()),
            TgAccount.id,
        )
        .limit(paging.limit)
        .offset(paging.offset)
    )
    return Page[AccountOut](
        items=[_to_out(account, count) for account, count in rows],
        total=total,
        limit=paging.limit,
        offset=paging.offset,
    )


# ---- bulk import (static paths first: they must not be read as an account id) ----


@router.post("/imports", status_code=201)
async def start_import(
    user: CurrentUser,
    db: Db,
    queue: Annotated[Queue, Depends(get_queue)],
    files: Annotated[list[UploadFile], File(description=".session files, their .json files, or .zip archives")],
    options: Annotated[str | None, Form(description="JSON of ImportOptions: own api_id / api_hash, proxy")] = None,
) -> ImportBatchOut:
    """Queues the sessions for the worker and returns the batch; poll `GET /accounts/imports/{id}` for progress.
    402 `PLAN_LIMIT` / `SUBSCRIPTION_EXPIRED` when the plan has no room for another account (the worker checks every
    session again, so a batch larger than the free room imports only what fits)."""
    await check_limit(db, user.id, LimitKind.ACCOUNTS)
    try:
        opts = ImportOptions.model_validate(json.loads(options)) if options else ImportOptions()
    except (ValueError, ValidationError) as exc:
        raise ApiError(422, "INVALID_IMPORT_OPTIONS", "The import options are invalid") from exc
    _check_own_api(opts.api_id, opts.api_hash)
    proxy = await _public_proxy(opts.proxy) if opts.proxy else None
    uploads = [Upload(f.filename or "", await f.read()) for f in files]
    batch = await import_service.create_batch(
        db,
        user.id,
        uploads,
        api_id=opts.api_id,
        api_hash=opts.api_hash,
        proxy=proxy,
    )
    await db.commit()
    for item_id in import_service.pending_ids(batch):
        await queue.enqueue("account_import", item_id, account=None, job_id=f"account_import:{item_id}")
    return _batch_out(batch)


@router.get("/countries")
async def account_countries(user: CurrentUser, db: Db) -> list[CountryCount]:
    """The user's accounts by the country of their phone number (for the filter), the most first."""
    return await country_counts(db, user.id)


@router.get("/imports")
async def list_imports(
    user: CurrentUser, db: Db, limit: Annotated[int, Query(ge=1, le=50)] = 10
) -> list[ImportBatchOut]:
    batches = await db.scalars(
        select(AccountImportBatch)
        .where(AccountImportBatch.user_id == user.id)
        .order_by(AccountImportBatch.id.desc())
        .limit(limit)
    )
    return [_batch_out(b) for b in batches]


@router.get("/imports/{batch_id}")
async def get_import(batch_id: int, user: CurrentUser, db: Db) -> ImportBatchOut:
    return _batch_out(await get_owned_or_404(db, AccountImportBatch, batch_id, user.id))


# ---- phone login ----


@router.post("/login/start")
async def start_login(
    body: LoginStart,
    user: CurrentUser,
    db: Db,
    store: Annotated[LoginStore, Depends(get_login_store)],
    throttle: Annotated[Throttle, Depends(get_throttle)],
) -> LoginStarted:
    """Sends the login code to the phone (Telegram app / SMS). 402 when the plan has no room for another account."""
    await check_limit(db, user.id, LimitKind.ACCOUNTS)
    _check_own_api(body.api_id, body.api_hash)
    phone = re.sub(r"[\s\-()]", "", body.phone)
    if not _PHONE.match(phone):
        raise ApiError(422, "INVALID_PHONE", "Invalid phone number")
    proxy = await _public_proxy(body.proxy) if body.proxy else None
    key = f"throttle:tg-login:{user.id}"
    await throttle.check(key, LOGIN_STARTS_PER_HOUR)
    await throttle.hit(key, 3600)
    try:
        login_id = await acc.start_login(
            store,
            user.id,
            phone if phone.startswith("+") else f"+{phone}",
            body.api_id,
            body.api_hash,
            proxy,
        )
    except TelegramConfigError as exc:
        raise ApiError(422, "NO_API_CREDENTIALS", str(exc)) from exc
    return LoginStarted(login_id=login_id)


@router.post("/login/complete", status_code=201)
async def complete_login(
    body: LoginComplete,
    user: CurrentUser,
    db: Db,
    store: Annotated[LoginStore, Depends(get_login_store)],
) -> AccountOut:
    """Code -> account. With two-step verification the answer is 400 `PASSWORD_REQUIRED`: call again with `password`."""
    account = await acc.complete_login(
        db, store, body.login_id, code=body.code, password=body.password, expected_user_id=user.id
    )
    return (await _outs(db, [account]))[0]


# ---- limits and actions on several accounts ----


@router.post("/limits")
async def set_limits(body: LimitsUpdate, user: CurrentUser, db: Db) -> list[AccountOut]:
    """Sending pace and limits of the chosen accounts at once."""
    accounts = await _owned_accounts(db, user, list(dict.fromkeys(body.ids)))
    if len(accounts) != len(set(body.ids)):
        raise ApiError(404, "NOT_FOUND", "Account not found")
    changes = {k: getattr(body, k) for k in body.model_fields_set - {"ids"}}
    for account in accounts.values():
        for field, value in changes.items():
            setattr(account, field, value)
    await db.commit()
    return await _outs(db, list(accounts.values()))


@router.post("/photos/clear")
async def clear_photos(
    body: PhotosClearRequest, user: CurrentUser, db: Db, queue: Annotated[Queue, Depends(get_queue)]
) -> ActionResult:
    """Delete all profile photos of the accounts (one account after another, with pauses)."""
    return await _profile_step(db, user, body.ids, queue, "account_photos_clear")


@router.post("/privacy")
async def set_privacy(
    body: PrivacyRequest, user: CurrentUser, db: Db, queue: Annotated[Queue, Depends(get_queue)]
) -> ActionResult:
    """Hide the phone number and/or forbid calls (`false` puts Telegram's defaults back). With neither given, the
    current state is read from Telegram. Watch `phone_hidden` / `calls_blocked` of the account."""
    return await _profile_step(db, user, body.ids, queue, "account_privacy", body.hide_phone, body.block_calls)


PROXY_CHECKS_PER_HOUR = 20


@router.post("/proxy-check")
async def proxy_check(
    body: ProxyCheckRequest,
    user: CurrentUser,
    db: Db,
    throttle: Annotated[Throttle, Depends(get_throttle)],
) -> ProxyCheckOut:
    """Try a proxy before an account sits behind it: its exit address, whether that is a datacenter or a known proxy,
    whether the address changes between requests (a rotating one gets sessions killed) and whether Telegram answers
    through it. Takes about 20 seconds. 422 `PROXY_HOST_INVALID` for an address that is not on the public internet."""
    key = f"throttle:proxy-check:{user.id}"
    await throttle.check(key, PROXY_CHECKS_PER_HOUR)
    await throttle.hit(key, 3600)
    existing = None
    if body.account_id is not None:
        account = await get_owned_or_404(db, TgAccount, body.account_id, user.id)
        existing = decrypt_proxy(account.proxy_enc)
    config = await _public_proxy(body.proxy, existing)
    result = await proxy_check_service.check(config)
    return ProxyCheckOut(
        ok=result.ok,
        type=result.type,
        exit_ip=result.exit_ip,
        country=result.country,
        country_code=result.country_code,
        other_country_code=result.other_country_code,
        leased=result.leased,
        city=result.city,
        org=result.org,
        hosting=result.hosting,
        mobile=result.mobile,
        known_proxy=result.known_proxy,
        rotates=result.rotates,
        telegram_ok=result.telegram_ok,
        telegram_ms=result.telegram_ms,
        notes=result.notes,
    )


PROFILE_STEP_STAGGER_SECONDS = 15  # between two accounts: the same change on many accounts at once looks automated


async def _profile_step(db: Db, user: Any, ids: list[int], queue: Queue, job: str, *args: Any) -> ActionResult:
    ids = list(dict.fromkeys(ids))
    accounts = await _owned_accounts(db, user, ids)
    result = ActionResult(done=[], skipped=[])
    # The job id keeps a double click from doing the same change twice, but two different changes (hide the number,
    # then forbid calls a second later) are two jobs: an id of "account + minute" dropped the second one.
    stamp = f"{int(time.time())}:{hashlib.sha1(repr(args).encode()).hexdigest()[:8]}"
    for account_id in ids:
        account = accounts.get(account_id)
        if account is None:
            result.skipped.append(ActionSkipped(id=account_id, code="NOT_FOUND"))
        elif account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
            result.skipped.append(ActionSkipped(id=account_id, code="ACCOUNT_NOT_ACTIVE"))
        else:
            job_id = await queue.enqueue(
                job,
                account_id,
                *args,
                account=account_id,
                job_id=f"{job}:{account_id}:{stamp}",
                defer_by=len(result.done) * PROFILE_STEP_STAGGER_SECONDS or None,
            )
            await queue.track(user.id, job_id)
            result.jobs.append(JobRef(id=account_id, job_id=job_id or ""))
            result.done.append(account_id)
    return result


@router.post("/actions")
async def run_action(
    body: ActionRequest, user: CurrentUser, db: Db, queue: Annotated[Queue, Depends(get_queue)]
) -> ActionResult:
    """One action for one or many accounts. Accounts that cannot take it are listed in `skipped` with the reason."""
    ids = list(dict.fromkeys(body.ids))
    if body.action == "delete" and body.log_out and len(ids) > LOG_OUT_MAX:
        raise ApiError(422, "LOG_OUT_LIMIT", "Too many accounts to log out at once", {"max": LOG_OUT_MAX})
    accounts = await _owned_accounts(db, user, ids)
    result = ActionResult(done=[], skipped=[])
    minute = int(time.time() // 60)

    async def enq(account_id: int, function: str, *args: Any, **kwargs: Any) -> None:
        """Queue a job and hand its id to the panel, which follows it instead of making the user reload."""
        job_id = await queue.enqueue(function, *args, account=account_id, **kwargs)
        await queue.track(user.id, job_id)
        result.jobs.append(JobRef(id=account_id, job_id=job_id or ""))

    for account_id in ids:
        account = accounts.get(account_id)
        if account is None:
            result.skipped.append(ActionSkipped(id=account_id, code="NOT_FOUND"))
            continue
        usable = account.status not in (AccountStatus.DEAD, AccountStatus.DISCONNECTED)
        try:
            match body.action:
                case "sync" | "spamcheck" if not usable:
                    result.skipped.append(ActionSkipped(id=account_id, code="ACCOUNT_NOT_ACTIVE"))
                    continue
                case "sync":
                    await enq(account_id, "sync_chats", account_id, job_id=f"sync_chats:{account_id}:manual:{minute}")
                case "spamcheck":
                    await enq(
                        account_id,
                        "spam_check",
                        account_id,
                        "manual",
                        job_id=f"spam_check:{account_id}:manual:{minute}",
                    )
                case "refresh":
                    await enq(
                        account_id, "account_refresh", account_id, job_id=f"account_refresh:{account_id}:{minute}"
                    )
                case "deactivate":
                    await acc.deactivate_account(db, account, user.id)
                case "reactivate":
                    acc.activate_account(db, account, user.id)
                    await db.commit()
                    await enq(
                        account_id, "account_refresh", account_id, job_id=f"account_refresh:{account_id}:{minute}"
                    )
                case "resume":
                    await acc.resume_account(db, account, user.id)
                case "backup_failover":  # a dead account takes its backup session now, not at the next look
                    if not account.backup_session_enc:
                        result.skipped.append(ActionSkipped(id=account_id, code="NO_BACKUP"))
                        continue
                    if account.status != AccountStatus.DEAD:
                        result.skipped.append(ActionSkipped(id=account_id, code="ACCOUNT_NOT_DEAD"))
                        continue
                    await enq(
                        account_id, "session_failover", account_id, job_id=f"failover:{account_id}:manual:{minute}"
                    )
                case "backup_create" | "backup_check" | "backup_remove" if not usable:
                    result.skipped.append(ActionSkipped(id=account_id, code="ACCOUNT_NOT_ACTIVE"))
                    continue
                case "backup_create":
                    if account.backup_session_enc and not body.replace:
                        result.skipped.append(ActionSkipped(id=account_id, code="BACKUP_EXISTS"))
                        continue
                    # one account after another: every new session sends the owner a "new login" notice
                    await enq(
                        account_id,
                        "backup_session_create",
                        account_id,
                        body.replace,
                        job_id=f"backup_create:{account_id}:manual:{minute}",
                        defer_by=len(result.done) * BACKUP_STAGGER_SECONDS or None,
                    )
                case "backup_check":
                    if not account.backup_session_enc:
                        result.skipped.append(ActionSkipped(id=account_id, code="NO_BACKUP"))
                        continue
                    await enq(
                        account_id,
                        "backup_session_check",
                        account_id,
                        job_id=f"backup_check:{account_id}:manual:{minute}",
                    )
                case "backup_remove":
                    if not account.backup_session_enc:
                        result.skipped.append(ActionSkipped(id=account_id, code="NO_BACKUP"))
                        continue
                    auth_hash = account.backup_auth_hash
                    backup_session.clear_backup(account)
                    event_service.account_event(db, account.id, AccountEventType.BACKUP_REMOVED)
                    await db.commit()
                    if auth_hash:  # end it in Telegram too, from the main session
                        await enq(
                            account_id,
                            "backup_session_drop",
                            account_id,
                            auth_hash,
                            job_id=f"backup_drop:{account_id}:{minute}",
                        )
                case "delete":
                    await acc.disconnect_account(db, account, user.id, log_out=body.log_out)
        except AccountError as exc:  # raised before anything changed, earlier accounts of the loop stay
            if "not paused" in str(exc):
                code = "NOT_PAUSED"
            elif "paused by the administration" in str(exc):
                code = "PAUSED_BY_ADMIN"
            elif "dead" in str(exc).lower():
                code = "ACCOUNT_DEAD"
            elif "frozen" in str(exc).lower():  # ADR-065: resuming would not help, Telegram refuses every send
                code = "ACCOUNT_FROZEN"
            elif "administration" in str(exc):
                code = "DISABLED_BY_ADMIN"
            else:
                code = "NOT_DISCONNECTED"
            result.skipped.append(ActionSkipped(id=account_id, code=code))
            continue
        except Exception:  # noqa: BLE001 - only "delete" talks to Telegram (log out): the account stays
            if body.action != "delete":
                raise
            result.skipped.append(ActionSkipped(id=account_id, code="LOG_OUT_FAILED"))
            continue
        result.done.append(account_id)
    await db.commit()
    return result


# ---- one account ----


@router.get("/{account_id}")
async def get_account(account_id: int, user: CurrentUser, db: Db) -> AccountDetailOut:
    account = await get_owned_or_404(db, TgAccount, account_id, user.id)
    count = await db.scalar(
        select(func.count()).where(AccountChat.account_id == account.id, AccountChat.is_member.is_(True))
    )
    await db.refresh(account, ["avatar"])  # a deferred column: loaded only for the detail
    return _detail(account, count or 0)


@router.patch("/{account_id}")
async def update_account(account_id: int, body: AccountUpdate, user: CurrentUser, db: Db) -> AccountDetailOut:
    """Own api_id / api_hash, proxy and the user's note. A running connection picks the api / proxy change up when it
    reconnects (within hours)."""
    account = await get_owned_or_404(db, TgAccount, account_id, user.id)
    fields = body.model_fields_set
    if fields & {"api_id", "api_hash"}:
        _check_own_api(body.api_id, body.api_hash)
        account.api_id = body.api_id
        account.api_hash_enc = crypto.encrypt(body.api_hash) if body.api_hash else None
    if "note" in fields:
        account.note = (body.note or "").strip() or None
    if "proxy" in fields:
        account.proxy_enc = encrypt_proxy(
            await _public_proxy(body.proxy, decrypt_proxy(account.proxy_enc)) if body.proxy else None
        )
    await db.commit()
    count = await db.scalar(
        select(func.count()).where(AccountChat.account_id == account.id, AccountChat.is_member.is_(True))
    )
    await db.refresh(account, ["avatar"])  # a deferred column: loaded only for the detail
    return _detail(account, count or 0)


@router.get("/{account_id}/health")
async def get_account_health(account_id: int, user: CurrentUser, db: Db) -> AccountHealthOut:
    """The health rating of the account (ADR-063): the risk of a serious incident within 7 days, the reasons and the
    last 30 days. Recomputed every 3 hours by the worker."""
    account = await get_owned_or_404(db, TgAccount, account_id, user.id)
    return AccountHealthOut.model_validate(await health.account_health(db, account))


@router.get("/{account_id}/events")
async def list_account_events(
    account_id: int,
    user: CurrentUser,
    db: Db,
    paging: Paging,
    type: Annotated[list[AccountEventType] | None, Query()] = None,
) -> Page[EventOut]:
    """The account's journal, newest first: FloodWait, @SpamBot checks, leaving groups, activity, profile changes."""
    account = await get_owned_or_404(db, TgAccount, account_id, user.id)
    items, total = await event_service.list_account_events(
        db, account.id, types=type, limit=paging.limit, offset=paging.offset
    )
    return Page[EventOut](
        items=[EventOut.model_validate(e) for e in items], total=total, limit=paging.limit, offset=paging.offset
    )
