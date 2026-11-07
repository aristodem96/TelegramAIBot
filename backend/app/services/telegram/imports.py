"""Bulk import of `.session` files (with optional `.json`) uploaded in the panel.

Files (or `.zip` archives) are paired by name, checked offline right away (not a session / broken json -> that item
fails at once) and stored as encrypted items; the worker connects them one by one (`account_import` job) so the panel
shows progress per file. The uploaded session is erased from the item as soon as it is processed. Callers commit.
"""

import io
import logging
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import crypto
from app.models import AccountImportBatch, AccountImportItem
from app.models.enums import ImportItemStatus
from app.services.billing.limits import BillingLimitError
from app.services.errors import ServiceError
from app.services.telegram import accounts as account_service
from app.services.telegram.accounts import AccountError
from app.services.telegram.client import ProxyConfig, TelegramConfigError, decrypt_proxy, encrypt_proxy
from app.services.telegram.sessions import InvalidSessionFile, parse_session_json, session_file_to_string

log = logging.getLogger(__name__)

MAX_ITEMS = 500  # sessions in one batch
MAX_FILE_BYTES = 5 * 1024 * 1024  # a .session / .json is a few dozen KB; anything bigger is not one
MAX_ZIP_ENTRIES = 5000
MAX_ZIP_UNPACKED = 200 * 1024 * 1024
STALE_AFTER = timedelta(seconds=60)  # a pending item older than this was lost between the API and the queue


class ImportBatchError(ServiceError):
    code = "IMPORT_ERROR"


@dataclass(slots=True)
class Upload:
    name: str
    data: bytes


@dataclass(slots=True)
class Candidate:
    filename: str  # shown to the user
    session: bytes
    json: bytes | None = None


@dataclass(slots=True)
class Rejected:
    filename: str
    code: str


@dataclass(slots=True)
class Collected:
    candidates: list[Candidate] = field(default_factory=list)
    rejected: list[Rejected] = field(default_factory=list)


def _key(directory: str, stem: str) -> tuple[str, str]:
    return directory.lower(), stem.lower()


def _unzip(upload: Upload) -> list[Upload]:
    """`.session` / `.json` entries of an archive, named with their folder so pairs are matched per folder.
    Sizes are enforced while reading (the declared ones can lie)."""
    if len(upload.data) > MAX_ZIP_UNPACKED:
        raise ImportBatchError("The archive is too big", code="ZIP_TOO_BIG", params={"filename": upload.name})
    try:
        archive = zipfile.ZipFile(io.BytesIO(upload.data))
    except zipfile.BadZipFile as exc:
        raise ImportBatchError("The archive is broken", code="BAD_ZIP", params={"filename": upload.name}) from exc
    infos = archive.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        raise ImportBatchError("The archive has too many files", code="ZIP_TOO_BIG", params={"filename": upload.name})
    out, total = [], 0
    for info in infos:
        path = PurePosixPath(info.filename.replace("\\", "/"))
        if info.is_dir() or path.name.startswith(".") or "__MACOSX" in path.parts:
            continue
        if path.suffix.lower() not in (".session", ".json"):
            continue
        with archive.open(info) as handle:
            data = handle.read(MAX_FILE_BYTES + 1)
        total += len(data)
        if len(data) > MAX_FILE_BYTES or total > MAX_ZIP_UNPACKED:
            raise ImportBatchError("The archive is too big", code="ZIP_TOO_BIG", params={"filename": upload.name})
        out.append(Upload(str(path.parent / path.name) if str(path.parent) != "." else path.name, data))
    return out


def collect(uploads: list[Upload]) -> Collected:
    """Pair `.session` with the `.json` of the same name (in the same folder, case-insensitive)."""
    files: list[Upload] = []
    result = Collected()
    for upload in uploads:
        suffix = PurePosixPath(upload.name).suffix.lower()
        if suffix == ".zip":
            files.extend(_unzip(upload))
        elif suffix in (".session", ".json"):
            files.append(upload)
        else:
            result.rejected.append(Rejected(PurePosixPath(upload.name).name, "UNSUPPORTED_FILE"))

    jsons: dict[tuple[str, str], Upload] = {}
    for f in files:
        path = PurePosixPath(f.name)
        if path.suffix.lower() == ".json":
            jsons[_key(str(path.parent), path.stem)] = f
    used: set[tuple[str, str]] = set()
    for f in files:
        path = PurePosixPath(f.name)
        if path.suffix.lower() != ".session":
            continue
        key = _key(str(path.parent), path.stem)
        meta = jsons.get(key) if key not in used else None
        used.add(key)
        if len(f.data) > MAX_FILE_BYTES:
            result.rejected.append(Rejected(path.name, "FILE_TOO_BIG"))
            continue
        result.candidates.append(Candidate(path.name, f.data, meta.data if meta else None))
    for key, f in jsons.items():
        if key not in used:
            result.rejected.append(Rejected(PurePosixPath(f.name).name, "ORPHAN_JSON"))
    return result


def _fail(item: AccountImportItem, code: str, text: str | None = None) -> None:
    item.status, item.error_code, item.error_text = ImportItemStatus.FAILED, code, (text or code)[:500]
    item.session_enc = item.json_enc = None
    item.done_at = datetime.now(UTC)


async def create_batch(
    db: AsyncSession,
    user_id: int,
    uploads: list[Upload],
    *,
    api_id: int | None = None,
    api_hash: str | None = None,
    proxy: ProxyConfig | None = None,
) -> AccountImportBatch:
    """Items that can be checked without Telegram are checked now: a bad file fails at once, a good one waits for the
    worker. Returns the batch; the caller enqueues `account_import` for the pending items (see `pending_ids`)."""
    if not uploads:
        raise ImportBatchError("No files", code="NO_FILES")
    collected = collect(uploads)
    if not collected.candidates and not collected.rejected:
        raise ImportBatchError("No .session files found", code="NO_FILES")
    if len(collected.candidates) > MAX_ITEMS:
        raise ImportBatchError("Too many sessions in one batch", code="TOO_MANY_FILES", params={"max": MAX_ITEMS})

    batch = AccountImportBatch(
        user_id=user_id,
        api_id=api_id,
        api_hash_enc=crypto.encrypt(api_hash) if api_hash else None,
        proxy_enc=encrypt_proxy(proxy),
    )
    db.add(batch)
    for c in collected.candidates:
        item = AccountImportItem(batch=batch, filename=c.filename, has_json=c.json is not None)
        db.add(item)
        try:
            session = session_file_to_string(c.session)
            if c.json is not None:
                parse_session_json(c.json)
                json_text = c.json.decode("utf-8")
        except InvalidSessionFile as exc:
            _fail(item, "INVALID_JSON_FILE" if "json" in str(exc).lower() else "INVALID_SESSION_FILE", str(exc))
        except UnicodeDecodeError:
            _fail(item, "INVALID_JSON_FILE", "The .json file is not UTF-8 text")
        else:
            item.session_enc = crypto.encrypt(session)
            item.json_enc = crypto.encrypt(json_text) if c.json is not None else None
    for r in collected.rejected:
        item = AccountImportItem(batch=batch, filename=r.filename)
        db.add(item)
        _fail(item, r.code)
    await db.flush()
    return batch


def pending_ids(batch: AccountImportBatch) -> list[int]:
    return [i.id for i in batch.items if i.status == ImportItemStatus.PENDING]


async def run_item(db: AsyncSession, item_id: int) -> str:
    """Connect one session (worker job). Safe to repeat: importing the same Telegram account twice updates it."""
    item = await db.get(AccountImportItem, item_id)
    if item is None or item.status != ImportItemStatus.PENDING or item.session_enc is None:
        return "noop"
    batch = await db.get(AccountImportBatch, item.batch_id)
    assert batch is not None
    try:
        account = await account_service.connect_string_session(
            db,
            batch.user_id,
            crypto.decrypt(item.session_enc),
            batch.api_id,
            crypto.decrypt(batch.api_hash_enc) if batch.api_hash_enc else None,
            decrypt_proxy(batch.proxy_enc),
            crypto.decrypt(item.json_enc).encode("utf-8") if item.json_enc else None,
        )
    except BillingLimitError as exc:
        _fail(item, exc.code, str(exc))
    except InvalidSessionFile as exc:
        _fail(item, "INVALID_JSON_FILE", str(exc))
    except AccountError as exc:
        _fail(item, "ACCOUNT_ERROR", str(exc))
    except TelegramConfigError as exc:
        _fail(item, "NO_API_CREDENTIALS", str(exc))
    except Exception as exc:  # noqa: BLE001 - network or Telegram trouble: report it on the item, keep the batch going
        log.warning("Account import item %s failed: %s", item_id, exc)
        _fail(item, "IMPORT_FAILED", f"{type(exc).__name__}: {exc}")
    else:
        item.status, item.account_id = ImportItemStatus.DONE, account.id
        item.session_enc = item.json_enc = None
        item.error_code = item.error_text = None
        item.done_at = datetime.now(UTC)
    await db.commit()
    return item.status.value


async def stale_pending_ids(db: AsyncSession, now: datetime | None = None, limit: int = 500) -> list[int]:
    """Pending items nobody has picked up (the API could not reach the queue): the tick enqueues them again."""
    cutoff = (now or datetime.now(UTC)) - STALE_AFTER
    rows = await db.scalars(
        select(AccountImportItem.id)
        .where(AccountImportItem.status == ImportItemStatus.PENDING, AccountImportItem.created_at <= cutoff)
        .order_by(AccountImportItem.id)
        .limit(limit)
    )
    return list(rows)
