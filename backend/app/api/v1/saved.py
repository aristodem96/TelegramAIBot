from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from app.api.deps import CurrentUser, Db, get_owned_or_404, get_result_store, get_throttle
from app.api.errors import ApiError, NotFound
from app.api.queue import Queue, get_queue
from app.models import TgAccount
from app.models.enums import AccountStatus
from app.schemas.posts import (
    SavedImportIn,
    SavedImportOut,
    SavedListIn,
    SavedListOut,
    SavedMessageOut,
)
from app.services.auth import Throttle
from app.services.job_results import ResultStore

router = APIRouter(prefix="/saved", tags=["saved"])

REQUESTS_PER_HOUR = 60
LIST_KIND, IMPORT_KIND = "saved_list", "saved_import"


async def _usable_account(db: Db, user_id: int, account_id: int) -> TgAccount:
    account = await get_owned_or_404(db, TgAccount, account_id, user_id)
    if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        raise ApiError(409, "ACCOUNT_NOT_ACTIVE", "The account is not connected")
    return account


async def _result(store: ResultStore, kind: str, result_id: str, user_id: int) -> dict[str, Any]:
    data = await store.get(kind, result_id)
    if data is None or data.get("user_id") != user_id:  # expired, unknown or someone else's: the same answer
        raise NotFound("Result")
    return data


def _list_out(result_id: str, data: dict[str, Any]) -> SavedListOut:
    return SavedListOut(
        id=result_id,
        status=data["status"],
        items=[
            SavedMessageOut(
                message_id=i["message_id"],
                date=datetime.fromisoformat(i["date"]),
                preview=i["preview"],
                media=i["media"],
            )
            for i in data.get("items", [])
        ],
        error_code=data.get("error_code"),
        error_text=data.get("error_text"),
    )


def _import_out(result_id: str, data: dict[str, Any]) -> SavedImportOut:
    return SavedImportOut(
        id=result_id,
        status=data["status"],
        post_id=data.get("post_id"),
        error_code=data.get("error_code"),
        error_text=data.get("error_text"),
    )


@router.post("/lists", status_code=202)
async def start_saved_list(
    body: SavedListIn,
    user: CurrentUser,
    db: Db,
    queue: Annotated[Queue, Depends(get_queue)],
    store: Annotated[ResultStore, Depends(get_result_store)],
    throttle: Annotated[Throttle, Depends(get_throttle)],
) -> SavedListOut:
    """Asks the account for its latest Saved Messages (an album is one entry). The worker does it; poll the result."""
    account = await _usable_account(db, user.id, body.account_id)
    key = f"throttle:saved:{user.id}"
    await throttle.check(key, REQUESTS_PER_HOUR)
    await throttle.hit(key, 3600)
    result_id = await store.create(LIST_KIND, user.id, account_id=account.id)
    await queue.enqueue("saved_list", result_id, account=account.id, job_id=f"saved_list:{result_id}")
    return _list_out(result_id, {"status": "pending"})


@router.get("/lists/{result_id}")
async def get_saved_list(
    result_id: str, user: CurrentUser, store: Annotated[ResultStore, Depends(get_result_store)]
) -> SavedListOut:
    return _list_out(result_id, await _result(store, LIST_KIND, result_id, user.id))


@router.post("/imports", status_code=202)
async def start_saved_import(
    body: SavedImportIn,
    user: CurrentUser,
    db: Db,
    queue: Annotated[Queue, Depends(get_queue)],
    store: Annotated[ResultStore, Depends(get_result_store)],
    throttle: Annotated[Throttle, Depends(get_throttle)],
) -> SavedImportOut:
    """Turns a Saved Messages entry into a post with its formatting, Premium emoji and media. The worker downloads the
    media; poll the result for the id of the new post."""
    account = await _usable_account(db, user.id, body.account_id)
    key = f"throttle:saved:{user.id}"
    await throttle.check(key, REQUESTS_PER_HOUR)
    await throttle.hit(key, 3600)
    result_id = await store.create(
        IMPORT_KIND, user.id, account_id=account.id, message_id=body.message_id, title=body.title
    )
    await queue.enqueue("saved_import", result_id, account=account.id, job_id=f"saved_import:{result_id}")
    return _import_out(result_id, {"status": "pending"})


@router.get("/imports/{result_id}")
async def get_saved_import(
    result_id: str, user: CurrentUser, store: Annotated[ResultStore, Depends(get_result_store)]
) -> SavedImportOut:
    return _import_out(result_id, await _result(store, IMPORT_KIND, result_id, user.id))
