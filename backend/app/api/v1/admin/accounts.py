from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Admin, Db, Owner, Paging, client_ip
from app.api.errors import NotFound
from app.api.naming import account_name
from app.api.v1.accounts import CountryParam
from app.api.v1.admin.common import audit_of, emails, grouped
from app.models import AccountChat, AccountEvent, Campaign, CampaignAccount, Chat, Publication, TgAccount, User
from app.models.enums import AccountStatus, CampaignStatus, PublicationStatus, SpamStatus
from app.schemas.accounts import CountryCount
from app.schemas.admin_moderation import (
    AdminAccountChat,
    AdminAccountDetail,
    AdminAccountEvent,
    AdminAccountRow,
    ExcludeChatIn,
    PauseIn,
    ReasonIn,
    SessionExportIn,
    SessionExportOut,
)
from app.schemas.common import Page
from app.services.admin import moderation as service
from app.services.telegram.country import country_counts, country_filter

router = APIRouter(prefix="/accounts", tags=["admin"])

SORTS = {
    "id": TgAccount.id,
    "created_at": TgAccount.created_at,
    "last_connected_at": TgAccount.last_connected_at,
    "status": TgAccount.status,
}


async def _account(db: AsyncSession, account_id: int) -> TgAccount:
    account = await db.get(TgAccount, account_id)
    if account is None:
        raise NotFound("TgAccount")
    return account


async def _rows(db: AsyncSession, accounts: list[TgAccount]) -> list[AdminAccountRow]:
    ids = [a.id for a in accounts]
    since = datetime.now(UTC) - timedelta(hours=24)
    chats = await grouped(
        db,
        select(AccountChat.account_id, func.count())
        .where(AccountChat.account_id.in_(ids), AccountChat.is_member.is_(True))
        .group_by(AccountChat.account_id),
    )
    failed = await grouped(
        db,
        select(Publication.account_id, func.count())
        .where(
            Publication.account_id.in_(ids),
            Publication.status == PublicationStatus.FAILED,
            Publication.scheduled_at >= since,
        )
        .group_by(Publication.account_id),
    )
    last = {
        account_id: at
        for account_id, at in (
            await db.execute(
                select(Publication.account_id, func.max(Publication.sent_at))
                .where(Publication.account_id.in_(ids), Publication.status == PublicationStatus.SENT)
                .group_by(Publication.account_id)
            )
        ).all()
    }
    owners = await emails(db, {a.user_id for a in accounts})
    return [
        AdminAccountRow(
            id=a.id,
            user_id=a.user_id,
            owner_email=owners.get(a.user_id),
            name=account_name(a),
            tg_user_id=a.tg_user_id,
            phone=a.phone,
            username=a.username,
            is_premium=a.is_premium,
            premium_until=a.premium_until,
            phone_country=a.phone_country,
            login_country=a.login_country,
            login_country_code=a.login_country_code,
            status=a.status,
            paused_until=a.paused_until,
            last_error=a.last_error,
            spam_status=a.spam_status,
            has_proxy=bool(a.proxy_enc),
            chats=chats.get(a.id, 0),
            failed_24h=failed.get(a.id, 0),
            last_activity_at=last.get(a.id),
            created_at=a.created_at,
        )
        for a in accounts
    ]


@router.get("")
async def admin_list_accounts(
    db: Db,
    paging: Paging,
    q: Annotated[
        str | None, Query(max_length=100, description="Name, @username, phone, Telegram id, account id")
    ] = None,
    owner: Annotated[str | None, Query(max_length=100, description="E-mail of the owner (part) or user id")] = None,
    user_id: int | None = None,
    status: AccountStatus | None = None,
    premium: bool | None = None,
    spam: Annotated[SpamStatus | None, Query(description="The last @SpamBot answer")] = None,
    country: CountryParam = None,
    sort: Annotated[str, Query(pattern="^-?(id|created_at|last_connected_at|status)$")] = "-id",
) -> Page[AdminAccountRow]:
    """Every Telegram account of the service. Filters combine."""
    where = []
    if q and q.strip():
        text = q.strip()
        like = f"%{text.replace('%', r'\%').replace('_', r'\_')}%"
        conditions = [TgAccount.first_name.ilike(like), TgAccount.username.ilike(like), TgAccount.phone.ilike(like)]
        if text.isdigit():
            conditions += [TgAccount.id == int(text), TgAccount.tg_user_id == int(text)]
        where.append(or_(*conditions))
    if owner and owner.strip():
        text = owner.strip()
        like = f"%{text.replace('%', r'\%').replace('_', r'\_')}%"
        conditions = [User.email.ilike(like)]
        if text.isdigit():
            conditions.append(User.id == int(text))
        where.append(or_(*conditions))
    if user_id:
        where.append(TgAccount.user_id == user_id)
    if status:
        where.append(TgAccount.status == status)
    if premium is not None:
        where.append(TgAccount.is_premium.is_(premium))
    if spam:
        where.append(TgAccount.spam_status == spam)
    if country:
        where.append(country_filter(country))
    base = select(TgAccount).join(User, User.id == TgAccount.user_id).where(*where)
    total = await db.scalar(select(func.count()).select_from(base.with_only_columns(TgAccount.id).subquery())) or 0
    column = SORTS[sort.lstrip("-")]
    order = column.desc().nulls_last() if sort.startswith("-") else column.asc().nulls_last()
    found = list(await db.scalars(base.order_by(order, TgAccount.id.desc()).limit(paging.limit).offset(paging.offset)))
    return Page[AdminAccountRow](items=await _rows(db, found), total=total, limit=paging.limit, offset=paging.offset)


@router.get("/countries")
async def admin_account_countries(db: Db) -> list[CountryCount]:
    """Accounts of every user by the country of their phone number, the most first."""
    return await country_counts(db)


async def _detail(db: AsyncSession, account_id: int) -> AdminAccountDetail:
    account = await _account(db, account_id)
    row = (await _rows(db, [account]))[0]
    week = datetime.now(UTC) - timedelta(days=7)

    async def sends(status: PublicationStatus) -> int:
        return (
            await db.scalar(
                select(func.count()).where(
                    Publication.account_id == account.id,
                    Publication.status == status,
                    Publication.scheduled_at >= week,
                )
            )
            or 0
        )

    active = (
        await db.scalar(
            select(func.count(func.distinct(Campaign.id)))
            .join(CampaignAccount, CampaignAccount.campaign_id == Campaign.id)
            .where(CampaignAccount.account_id == account.id, Campaign.status == CampaignStatus.ACTIVE)
        )
        or 0
    )
    links = (
        await db.execute(
            select(AccountChat, Chat)
            .join(Chat, Chat.id == AccountChat.chat_id)
            .where(AccountChat.account_id == account.id)
            .order_by(AccountChat.is_excluded.desc(), AccountChat.consecutive_errors.desc(), Chat.title)
            .limit(500)
        )
    ).all()
    events = list(
        await db.scalars(
            select(AccountEvent)
            .where(AccountEvent.account_id == account.id)
            .order_by(AccountEvent.created_at.desc(), AccountEvent.id.desc())
            .limit(30)
        )
    )
    return AdminAccountDetail(
        **row.model_dump(),
        has_own_api=account.api_id is not None,
        spam_until=account.spam_until,
        spam_checked_at=account.spam_checked_at,
        last_connected_at=account.last_connected_at,
        active_campaigns=active,
        sent_7d=await sends(PublicationStatus.SENT),
        failed_7d=await sends(PublicationStatus.FAILED),
        chat_list=[
            AdminAccountChat(
                chat_id=chat.id,
                title=chat.title,
                username=chat.username,
                type=chat.type,
                is_member=link.is_member,
                is_admin=link.is_admin,
                is_excluded=link.is_excluded,
                excluded_reason=link.excluded_reason,
                consecutive_errors=link.consecutive_errors,
                last_success_at=link.last_success_at,
                last_error_at=link.last_error_at,
            )
            for link, chat in links
        ],
        events=[AdminAccountEvent.model_validate(e) for e in events],
        audit=await audit_of(db, "tg_account", account.id),
    )


@router.get("/{account_id}")
async def admin_get_account(account_id: int, db: Db) -> AdminAccountDetail:
    """The account's card: status, groups with their pool state, recent events and admin actions."""
    return await _detail(db, account_id)


@router.post("/{account_id}/pause")
async def admin_pause_account(
    account_id: int, body: PauseIn, admin: Admin, db: Db, request: Request
) -> AdminAccountDetail:
    """Nothing is sent from the account for `hours`."""
    await service.pause_account(
        db, admin, await _account(db, account_id), body.hours, body.reason.strip(), client_ip(request)
    )
    await db.commit()
    return await _detail(db, account_id)


@router.post("/{account_id}/resume")
async def admin_resume_account(account_id: int, admin: Admin, db: Db, request: Request) -> AdminAccountDetail:
    """End a pause that an admin set."""
    await service.resume_account(db, admin, await _account(db, account_id), client_ip(request))
    await db.commit()
    return await _detail(db, account_id)


@router.post("/{account_id}/deactivate")
async def admin_deactivate_account(
    account_id: int, body: ReasonIn, admin: Admin, db: Db, request: Request
) -> AdminAccountDetail:
    """Switch the account off; its owner cannot switch it back on."""
    await service.deactivate_account(db, admin, await _account(db, account_id), body.reason.strip(), client_ip(request))
    await db.commit()
    return await _detail(db, account_id)


@router.post("/{account_id}/reactivate")
async def admin_reactivate_account(account_id: int, admin: Admin, db: Db, request: Request) -> AdminAccountDetail:
    await service.reactivate_account(db, admin, await _account(db, account_id), client_ip(request))
    await db.commit()
    return await _detail(db, account_id)


@router.post("/{account_id}/exclude-chat")
async def admin_exclude_chat(
    account_id: int, body: ExcludeChatIn, admin: Admin, db: Db, request: Request
) -> AdminAccountDetail:
    """Take a group out of the account's sending pool."""
    await service.exclude_chat(
        db, admin, await _account(db, account_id), body.chat_id, body.reason.strip(), client_ip(request)
    )
    await db.commit()
    return await _detail(db, account_id)


@router.post("/{account_id}/include-chat/{chat_id}")
async def admin_include_chat(
    account_id: int, chat_id: int, admin: Admin, db: Db, request: Request
) -> AdminAccountDetail:
    await service.include_chat(db, admin, await _account(db, account_id), chat_id, client_ip(request))
    await db.commit()
    return await _detail(db, account_id)


@router.post("/{account_id}/disconnect", status_code=204)
async def admin_disconnect_account(account_id: int, body: ReasonIn, admin: Admin, db: Db, request: Request) -> None:
    """Delete the account from the service (the Telegram session itself is not touched)."""
    await service.disconnect_account(db, admin, await _account(db, account_id), body.reason.strip(), client_ip(request))
    await db.commit()


@router.post("/{account_id}/export-session")
async def admin_export_session(
    account_id: int, body: SessionExportIn, owner: Owner, db: Db, request: Request, response: Response
) -> SessionExportOut:
    """Owner only. The account's session as a StringSession or a `.session` file, for a check in the last resort.
    A reason is required; the export is written to the audit log (without the secret) before the answer."""
    account = await _account(db, account_id)
    filename, content, api_id, api_hash = service.export_session(
        db, owner, account, body.reason.strip(), body.format, client_ip(request)
    )
    await db.commit()
    response.headers["Cache-Control"] = "no-store"
    return SessionExportOut(
        format=body.format,
        filename=filename,
        content=content,
        api_id=api_id,
        api_hash=api_hash,
    )
