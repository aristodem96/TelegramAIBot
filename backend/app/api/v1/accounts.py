from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.api.deps import CurrentUser, Db, Paging, get_owned_or_404
from app.models import AccountChat, TgAccount
from app.models.enums import AccountStatus
from app.schemas.accounts import AccountOut
from app.schemas.common import Page

router = APIRouter(prefix="/accounts", tags=["accounts"])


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
            "chats_count": chats_count,
        }
    )


@router.get("")
async def list_accounts(
    user: CurrentUser,
    db: Db,
    paging: Paging,
    status: Annotated[AccountStatus | None, Query()] = None,
) -> Page[AccountOut]:
    where = [TgAccount.user_id == user.id]
    if status is not None:
        where.append(TgAccount.status == status)
    total = await db.scalar(select(func.count()).select_from(TgAccount).where(*where)) or 0
    rows = await db.execute(
        select(TgAccount, _chats_count()).where(*where).order_by(TgAccount.id).limit(paging.limit).offset(paging.offset)
    )
    items = [_to_out(account, count) for account, count in rows]
    return Page[AccountOut](items=items, total=total, limit=paging.limit, offset=paging.offset)


@router.get("/{account_id}")
async def get_account(account_id: int, user: CurrentUser, db: Db) -> AccountOut:
    account = await get_owned_or_404(db, TgAccount, account_id, user.id)
    count = await db.scalar(
        select(func.count()).where(AccountChat.account_id == account.id, AccountChat.is_member.is_(True))
    )
    return _to_out(account, count or 0)
