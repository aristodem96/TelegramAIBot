"""What an admin does with accounts, posts and campaigns of the users (docs/modules/admin.md, section 3, 7.4b).
Every action goes to the audit log (`admin.account.*`, `admin.post.*`, `admin.campaign.*`) with a reason; the caller
commits. Like for users, an admin acts on ordinary users' objects and their own, never on other admins' or owners'."""

import base64
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import crypto
from app.models import AccountChat, Campaign, Post, TgAccount, User
from app.models.enums import AccountEventType, AccountStatus, CampaignStatus, UserRole
from app.services.admin.users import AdminError, ensure_can_manage
from app.services.events import account_event, audit
from app.services.posting.campaigns import stop_campaign
from app.services.telegram.accounts import ADMIN_DISABLED, ADMIN_PAUSE
from app.services.telegram.sessions import string_to_session_file


def _now() -> datetime:
    return datetime.now(UTC)


def _conflict(message: str, code: str) -> AdminError:
    return AdminError(message, code=code, kind="conflict")


async def _owner(db: AsyncSession, actor: User, user_id: int) -> User:
    owner = await db.get(User, user_id)
    if owner is None:  # cannot happen: the rows cascade
        raise AdminError("User not found", code="NOT_FOUND", kind="not_found")
    ensure_can_manage(actor, owner, self_ok=True)
    return owner


# ---- accounts ----


async def pause_account(
    db: AsyncSession, actor: User, account: TgAccount, hours: int, reason: str, ip: str | None = None
) -> None:
    """Nothing is sent from the account for `hours`; it comes back by itself (or earlier with `resume_account`)."""
    await _owner(db, actor, account.user_id)
    if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        raise _conflict("The account is not working", "ACCOUNT_NOT_ACTIVE")
    until = _now() + timedelta(hours=hours)
    account_event(db, account.id, AccountEventType.STATUS_CHANGED, old=account.status, new="paused", reason="admin")
    account.status, account.paused_until, account.last_error = AccountStatus.PAUSED, until, ADMIN_PAUSE
    audit(db, actor.id, "admin.account.pause", "tg_account", account.id, ip=ip, reason=reason, hours=hours,
          user_id=account.user_id)  # fmt: skip


async def resume_account(db: AsyncSession, actor: User, account: TgAccount, ip: str | None = None) -> None:
    """End a pause early. Only a pause set by an admin: the others (FloodWait, spam block) are Telegram's."""
    await _owner(db, actor, account.user_id)
    if account.status != AccountStatus.PAUSED or account.last_error != ADMIN_PAUSE:
        raise _conflict("The account is not paused by the administration", "NOT_PAUSED_BY_ADMIN")
    account_event(db, account.id, AccountEventType.STATUS_CHANGED, old="paused", new="active", reason="admin")
    account.status, account.paused_until, account.last_error = AccountStatus.ACTIVE, None, None
    audit(db, actor.id, "admin.account.resume", "tg_account", account.id, ip=ip, user_id=account.user_id)


async def deactivate_account(
    db: AsyncSession, actor: User, account: TgAccount, reason: str, ip: str | None = None
) -> None:
    """Switch the account off; the owner cannot switch it back on (only an admin can). Data and session stay."""
    await _owner(db, actor, account.user_id)
    if account.status == AccountStatus.DEAD:
        raise _conflict("The account session is dead", "ACCOUNT_DEAD")
    if account.status == AccountStatus.DISCONNECTED and account.last_error == ADMIN_DISABLED:
        raise _conflict("The account is already switched off", "ALREADY_DISABLED")
    account_event(db, account.id, AccountEventType.STATUS_CHANGED, old=account.status, new="disconnected",
                  reason="admin")  # fmt: skip
    account.status, account.paused_until, account.last_error = AccountStatus.DISCONNECTED, None, ADMIN_DISABLED
    audit(db, actor.id, "admin.account.deactivate", "tg_account", account.id, ip=ip, reason=reason,
          user_id=account.user_id)  # fmt: skip


async def reactivate_account(db: AsyncSession, actor: User, account: TgAccount, ip: str | None = None) -> None:
    """Undo `deactivate_account`. The session is not checked here: the owner's refresh (or the first send) does."""
    await _owner(db, actor, account.user_id)
    if account.status != AccountStatus.DISCONNECTED or account.last_error != ADMIN_DISABLED:
        raise _conflict("The account is not switched off by the administration", "NOT_DISABLED_BY_ADMIN")
    account_event(db, account.id, AccountEventType.STATUS_CHANGED, old="disconnected", new="active", reason="admin")
    account.status, account.last_error = AccountStatus.ACTIVE, None
    audit(db, actor.id, "admin.account.reactivate", "tg_account", account.id, ip=ip, user_id=account.user_id)


async def disconnect_account(
    db: AsyncSession, actor: User, account: TgAccount, reason: str, ip: str | None = None
) -> None:
    """Delete the account from the service with its memberships. The Telegram session is not touched."""
    await _owner(db, actor, account.user_id)
    audit(db, actor.id, "admin.account.disconnect", "tg_account", account.id, ip=ip, reason=reason,
          user_id=account.user_id, tg_user_id=account.tg_user_id)  # fmt: skip
    await db.delete(account)


async def _link(db: AsyncSession, account_id: int, chat_id: int) -> AccountChat:
    link = await db.scalar(
        select(AccountChat).where(AccountChat.account_id == account_id, AccountChat.chat_id == chat_id)
    )
    if link is None:
        raise AdminError("The account is not linked to this chat", code="NOT_FOUND", kind="not_found")
    return link


async def exclude_chat(
    db: AsyncSession, actor: User, account: TgAccount, chat_id: int, reason: str, ip: str | None = None
) -> None:
    """Take the group out of the account's sending pool; the owner sees the reason and can return it."""
    await _owner(db, actor, account.user_id)
    link = await _link(db, account.id, chat_id)
    link.is_excluded, link.excluded_reason, link.excluded_at = True, f"Administration: {reason}", _now()
    audit(db, actor.id, "admin.account.exclude_chat", "tg_account", account.id, ip=ip, reason=reason,
          chat_id=chat_id, user_id=account.user_id)  # fmt: skip


async def include_chat(db: AsyncSession, actor: User, account: TgAccount, chat_id: int, ip: str | None = None) -> None:
    await _owner(db, actor, account.user_id)
    link = await _link(db, account.id, chat_id)
    link.is_excluded, link.excluded_reason, link.excluded_at, link.consecutive_errors = False, None, None, 0
    audit(db, actor.id, "admin.account.include_chat", "tg_account", account.id, ip=ip, chat_id=chat_id,
          user_id=account.user_id)  # fmt: skip


# ---- posts and campaigns ----


async def block_post(db: AsyncSession, actor: User, post: Post, reason: str, ip: str | None = None) -> None:
    """The post cannot be edited or sent, in any campaign; the owner sees the reason. Queued sends are skipped by the
    publisher (POST_BLOCKED)."""
    await _owner(db, actor, post.user_id)
    post.is_blocked, post.blocked_reason, post.blocked_at = True, reason, _now()
    audit(db, actor.id, "admin.post.block", "post", post.id, ip=ip, reason=reason, user_id=post.user_id)


async def unblock_post(db: AsyncSession, actor: User, post: Post, ip: str | None = None) -> None:
    await _owner(db, actor, post.user_id)
    if not post.is_blocked:
        raise _conflict("The post is not blocked", "POST_NOT_BLOCKED")
    post.is_blocked, post.blocked_reason, post.blocked_at = False, None, None
    audit(db, actor.id, "admin.post.unblock", "post", post.id, ip=ip, user_id=post.user_id)


async def stop_campaign_of_user(
    db: AsyncSession, actor: User, campaign: Campaign, reason: str, ip: str | None = None
) -> int:
    """Finish a running or paused campaign; queued sends are skipped. Returns how many."""
    await _owner(db, actor, campaign.user_id)
    if campaign.status not in (CampaignStatus.ACTIVE, CampaignStatus.PAUSED):
        raise _conflict("The campaign is not running", "CAMPAIGN_NOT_ACTIVE")
    skipped = await stop_campaign(db, campaign)
    audit(db, actor.id, "admin.campaign.stop", "campaign", campaign.id, ip=ip, reason=reason,
          user_id=campaign.user_id, skipped=skipped)  # fmt: skip
    return skipped


# ---- session export ----


def export_session(
    db: AsyncSession, actor: User, account: TgAccount, reason: str, fmt: str, ip: str | None = None
) -> tuple[str, str, int | None, str | None]:
    """Decrypt the account's session for the owner of the service (docs/modules/admin.md, section 5). Returns
    `(filename, content, api_id, api_hash)`. The audit entry is written first and never holds the secret; the caller
    must commit it before the secret leaves the server."""
    if actor.role != UserRole.OWNER:
        raise AdminError("Only an owner exports sessions", code="OWNER_ONLY", kind="forbidden")
    audit(db, actor.id, "admin.account.export_session", "tg_account", account.id, ip=ip, reason=reason, format=fmt,
          user_id=account.user_id, tg_user_id=account.tg_user_id)  # fmt: skip
    session = crypto.decrypt(account.session_enc)
    name = f"account-{account.id}-{account.tg_user_id}"
    if fmt == "file":
        content, filename = base64.b64encode(string_to_session_file(session)).decode(), f"{name}.session"
    else:
        content, filename = session, f"{name}.txt"
    api_hash = crypto.decrypt(account.api_hash_enc) if account.api_hash_enc else None
    return filename, content, account.api_id, api_hash
