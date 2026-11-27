"""Telegram worker (arq).

Run: arq app.workers.tg_worker.WorkerSettings   (several processes may run in parallel)

- tick (every 30 s, one run across all workers): plan due campaigns, enqueue due publications.
- publish(publication_id): send through the shared ClientPool, schedule retries and fallbacks.
- join(item_id): join a group / channel / chat folder (bulk join tasks), paced per account.
- join_preview(preview_id): check join links for the panel with one account (result in Redis).
- saved_list(result_id) / saved_import(result_id): the panel's import of a post from an account's Saved Messages.
- account_access(kind, result_id): Telegram codes, sessions, ending a foreign session (panel, ADR-034).
- sync_chats(account_id): re-sync the account's chats after it joined new ones.
- backup_session_create / _check / _drop, session_failover: the backup session of an account (ADR-043); `tick`
  finds dead accounts with a backup and the backups that were not looked at for a day.
- direct_send(recipient_id): one private message of a campaign to one person (ADR-044); `tick` plans the people and
  queues the ones whose time has come.
- premium_quote / premium_pay / premium_check(order_id): buying Premium for an account by card through @PremiumBot
  (ADR-045); the card token comes from the browser through Redis, the card itself never reaches the worker.
- account_photos_clear / account_privacy(account_id, …): delete the profile photos, hide the phone number, forbid calls.
- spam_check(account_id, trigger): ask @SpamBot after a likely spam block, pause or release the account (ADR-019).
- interaction_step(member_id): one action of one account of an interaction group (ADR-020).
- account_import(item_id): connect one uploaded .session of a bulk import (panel).
- account_refresh(account_id): check the session and update the profile / Premium flag (panel button).
- catalog_check(entry_ids): check catalog links (ADR-031) with service accounts picked at random.
- discovery_search(search_id): topic group search with one account of the user (ADR-042).
- collection_step(collection_id): after the lead account joined the chosen groups: make the folders and share them.
- owner_task_prepare(run_id) / owner_task_item(item_id): global tasks of the service owner (ADR-036): AI texts of a
  run, then one account's message, sent ahead of the account's own work (urgent use of the pool).
"""

import asyncio
import contextlib
import logging
import os
import random
import socket
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

from arq import Retry, cron, func
from arq.connections import RedisSettings
from redis.exceptions import LockError
from sqlalchemy import or_, select
from telethon import errors as tg_errors

from app.core.config import get_settings
from app.db.session import SessionFactory
from app.models import (
    AccountFolder,
    AutoReplyTemplate,
    Campaign,
    CampaignRecipient,
    CatalogEntry,
    Chat,
    DiscoverySearch,
    GroupCollection,
    JoinItem,
    OwnerTask,
    OwnerTaskItem,
    PremiumOrder,
    ProfileItem,
    Publication,
    TgAccount,
)
from app.models.enums import (
    AccountEventType,
    AccountStatus,
    CollectionStatus,
    DiscoveryStatus,
    OwnerItemStatus,
    OwnerTaskStatus,
    PremiumOrderStatus,
    PublicationStatus,
    RecipientStatus,
    ScheduleType,
    SpamStatus,
)
from app.services import catalog
from app.services import discovery as discovery_service
from app.services import premium as premium_service
from app.services.ai.campaign_chat import delete_old_chats as delete_old_ai_chats
from app.services.ai.generator import AiError, record_usage
from app.services.analytics.problems import reconcile as reconcile_problems
from app.services.auto_reply import runner as auto_reply
from app.services.auto_reply.inbox import Inbox
from app.services.billing import payou
from app.services.billing.cryptobot import CryptoPayClient, CryptoPayError
from app.services.billing.expiry import pause_expired
from app.services.billing.payments import pending_payments, sync_invoices, sync_payou
from app.services.events import account_event
from app.services.health.snapshots import label_snapshots, take_snapshots
from app.services.health.training import TRAIN_AT, TRAIN_WEEKDAY
from app.services.health.training import train as train_health
from app.services.interaction import scheduler as interaction_scheduler
from app.services.job_results import ResultStore
from app.services.owner_tasks import sender as owner_sender
from app.services.owner_tasks import service as owner_tasks
from app.services.owner_tasks import texts as owner_texts
from app.services.posting import ai_campaign, limits
from app.services.posting import direct as direct_planner
from app.services.posting.campaigns import end_expired_campaigns, hand_over_account_sends
from app.services.posting.dispatch import dispatch
from app.services.posting.planner import due_campaigns, fallback_publication, plan_campaign, send_interval
from app.services.posting.publications import publication_job_id
from app.services.posting.schedule import TICK_SECONDS
from app.services.settings import account_limits, maintenance_on
from app.services.telegram import account_card, account_privacy, chat_activity, freeze, premium_buy, profiles
from app.services.telegram import backup_session as backup
from app.services.telegram import discovery as tg_discovery
from app.services.telegram import imports as account_imports
from app.services.telegram.access import AccessError, run_access
from app.services.telegram.accounts import (
    ADMIN_DISABLED,
    ADMIN_PAUSE,
    DEAD_SESSION_ERRORS,
    NO_CONNECTION,
    AccountError,
    refresh_account,
)
from app.services.telegram.activity import ActivityRunner, ActivitySwitch, activity_options
from app.services.telegram.chats import due_chat_syncs, sync_account_chats
from app.services.telegram.direct_sender import DirectSender
from app.services.telegram.discovery_cache import DiscoveryCache
from app.services.telegram.errors import wait_seconds
from app.services.telegram.folder_build import BuildFailed, build_folders
from app.services.telegram.folders import FolderLinkError, pull_folder_updates, refresh_folder_links
from app.services.telegram.folders import create_folder_link as create_folder_link_service
from app.services.telegram.folders import leave_folder as leave_folder_service
from app.services.telegram.join_preview import PreviewStore, run_preview
from app.services.telegram.joiner import (
    JoinTaskError,
    classify_join_error,
    create_join_task,
    due_join_items,
    join_job_id,
    run_join_item,
)
from app.services.telegram.leave import due_auto_leaves
from app.services.telegram.leave import leave_chat as leave_chats_service
from app.services.telegram.pool import AccountBusy, ClientPool
from app.services.telegram.publisher import Publisher
from app.services.telegram.reactions import ReactionLimiter
from app.services.telegram.saved_import import ImportError_, import_saved_message, list_saved
from app.services.telegram.sent_check import not_in_flight
from app.services.telegram.spam import (
    FLOOD_CHECK_MARGIN,
    FLOOD_SUFFIX,
    NO_REPLY,
    SpamCheck,
    apply_spam_check,
    ask_spambot,
    release_waiting,
    should_ask,
)
from app.services.telegram.spam_ai import classify_spambot_reply
from app.workers import queues

log = logging.getLogger(__name__)

ENQUEUE_BATCH = 500
# Publications are queued this long before their time: sends of one account are spaced by the pool anyway.
ENQUEUE_AHEAD = timedelta(seconds=60)
BUSY_RETRY_SECONDS = 30
# A publication stuck in PENDING after being enqueued is enqueued again after this delay.
REENQUEUE_AFTER = timedelta(minutes=5)


def _now() -> datetime:
    return datetime.now(UTC)


SPAM_CHECK_DEDUP = 600  # seconds: at most one @SpamBot check of an account per this window


async def enqueue_spam_check(redis: Any, account_id: int, trigger: str, delay: int = 0) -> None:
    """One @SpamBot check per account per window; `delay` postpones it (until a FloodWait is over)."""
    window = int((time.time() + delay) // SPAM_CHECK_DEDUP)
    await queues.enqueue(redis, "spam_check", account_id, trigger, account=account_id,
                         _job_id=f"spam_check:{account_id}:{window}", _defer_by=delay or None)  # fmt: skip


async def publish(ctx: dict[str, Any], publication_id: int) -> str:
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        pub = await db.get(Publication, publication_id)
        if pub is None or pub.status in (PublicationStatus.SENT, PublicationStatus.SKIPPED):
            return "noop"
        account = await db.get(TgAccount, pub.account_id)
        if account is None:
            return "no account"
        campaign = await db.get(Campaign, pub.campaign_id) if pub.campaign_id else None
        chat = await db.get(Chat, pub.chat_id)
        kind = limits.kind_of(chat) if chat is not None else None
        defaults = await account_limits(db)  # the owner's sending limits from the admin area (ADR-040)
        await db.commit()  # release the DB connection while the account waits its pause (with idle activity)
        try:
            if account.status == AccountStatus.DEAD:  # fails at the check (ACCOUNT_DEAD, fallback) without connecting
                outcome = await Publisher(db).publish(publication_id)
            else:
                interval = send_interval(campaign, account=account, kind=kind, defaults=defaults)
                activity = activity_options(campaign)
                async with pool.client(account, send=True, interval=interval, activity=activity,
                                       keep_alive=True) as client:  # fmt: skip
                    db.expunge_all()  # the pause may be long: the publisher loads fresh rows (status, pause, links)
                    outcome = await Publisher(db).publish(publication_id, client)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except DEAD_SESSION_ERRORS:  # refused on connecting: the pool marked the account dead
            db.expunge_all()
            outcome = await Publisher(db).publish(publication_id)

        if outcome.account_dead:
            await pool.forget(account.id)
        if outcome.account_frozen:
            await mark_frozen(account.id, outcome.code or freeze.FROZEN, "publish", ctx["redis"])
        if outcome.leave_candidate:  # the job checks the owner's auto-leave setting
            await queues.enqueue(ctx["redis"], "leave_chat", account.id, pub.chat_id, outcome.leave_reason,
                                 account=account.id, _job_id=f"leave:{account.id}:{pub.chat_id}")  # fmt: skip
        if outcome.spam_check:
            trigger = "publish" + (FLOOD_SUFFIX if outcome.spam_flood else "")
            await enqueue_spam_check(ctx["redis"], account.id, trigger)
        if outcome.status == PublicationStatus.FAILED and outcome.fallback:
            pub = await db.get(Publication, publication_id)
            if pub is not None:
                replacement = await fallback_publication(db, pub)
                await db.commit()
                if replacement is not None:
                    await queues.enqueue(ctx["redis"], "publish", replacement.id, account=replacement.account_id,
                                         _job_id=publication_job_id(replacement))  # fmt: skip
        return f"{outcome.status.value} {outcome.code or ''}".strip()


async def direct_send(ctx: dict[str, Any], recipient_id: int) -> str:
    """One private message of a campaign to one person (ADR-044), through the pool like a group send."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        rec = await db.get(CampaignRecipient, recipient_id)
        if rec is None or rec.status != RecipientStatus.QUEUED or rec.account_id is None:
            return "noop"
        account = await db.get(TgAccount, rec.account_id)
        campaign = await db.get(Campaign, rec.campaign_id)
        if account is None or campaign is None:
            return "no account"
        interval = send_interval(campaign, account=account)
        await db.commit()  # release the DB connection while the account waits its pause
        try:
            if account.status == AccountStatus.DEAD:
                outcome = await DirectSender(db).send(recipient_id)
            else:
                async with pool.client(account, send=True, interval=interval, keep_alive=True) as client:
                    db.expunge_all()
                    outcome = await DirectSender(db).send(recipient_id, client)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except DEAD_SESSION_ERRORS:  # refused on connecting: the pool marked the account dead
            db.expunge_all()
            outcome = await DirectSender(db).send(recipient_id)
        if outcome.account_dead:
            await pool.forget(account.id)
        if outcome.account_frozen:
            await mark_frozen(account.id, outcome.code or freeze.FROZEN, "direct", ctx["redis"])
        if outcome.spam_check:  # PeerFlood / restricted: the account stops and is checked (owner's choice)
            trigger = "direct" + (FLOOD_SUFFIX if outcome.spam_flood else "")
            await enqueue_spam_check(ctx["redis"], account.id, trigger)
        return f"{outcome.status.value} {outcome.code or ''}".strip()


async def _premium_order(
    db: Any, order_id: int, *statuses: PremiumOrderStatus
) -> tuple[PremiumOrder, TgAccount] | None:
    order = await db.get(PremiumOrder, order_id)
    if order is None or order.status not in statuses:
        return None
    account = await db.get(TgAccount, order.account_id)
    if account is None:
        return None
    if account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
        premium_service.fail(order, "ACCOUNT_NOT_ACTIVE")
        await db.commit()
        return None
    return order, account


async def _premium_error(ctx: dict[str, Any], db: Any, order: PremiumOrder, account: TgAccount, exc: Exception) -> str:
    """A failed step of a purchase: recorded for the panel; never retried by itself (it could charge twice)."""
    await db.rollback()
    order = await db.get(PremiumOrder, order.id)  # type: ignore[assignment]
    if isinstance(exc, premium_buy.PremiumBuyError):
        code, text = exc.code, str(exc)
    elif isinstance(exc, backup.BackupError):  # the backup a purchase needs is not there (ADR-055)
        code, text = exc.code, backup.ready_at(account).isoformat()
    elif isinstance(exc, DEAD_SESSION_ERRORS):
        code, text = "ACCOUNT_DEAD", type(exc).__name__
        await ctx["pool"].forget(account.id)
    else:
        log.warning("Premium order %s failed: %s: %s", order.id, type(exc).__name__, exc)
        code, text = type(exc).__name__.removesuffix("Error").upper() or "UNEXPECTED", str(exc)
    premium_service.fail(order, code, text)
    await db.commit()
    return f"failed {code}"


@contextlib.asynccontextmanager
async def _premium_client(pool: ClientPool, account: TgAccount, via_backup: bool) -> AsyncIterator[Any]:
    """The session a purchase talks through: the backup for an account Telegram refuses payments to (ADR-055)."""
    if via_backup:
        async with backup.payment_client(account) as client:
            yield client
    else:
        async with pool.client(account, urgent=True) as client:
            yield client


def _not_ready(order: PremiumOrder, account: TgAccount) -> None:
    """The backup this purchase needs is not made yet: the order says when it will be (an ISO time for the panel)."""
    premium_service.fail(order, "PAYMENT_SESSION_NOT_READY", backup.ready_at(account).isoformat())


async def premium_quote(ctx: dict[str, Any], order_id: int) -> str:
    """Ask @PremiumBot for the monthly invoice and read its payment form: the price and who takes the card. An iPhone
    account asks through its backup session; another one switches to it when Telegram refuses (ADR-055)."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        found = await _premium_order(db, order_id, PremiumOrderStatus.QUOTING)
        if found is None:
            return "noop"
        order, account = found
        via_backup = backup.pays_via_backup(account)
        if via_backup and not backup.payment_ready(account):
            _not_ready(order, account)
            await db.commit()
            return "waiting for the backup"
        await db.commit()
        try:
            try:
                async with _premium_client(pool, account, via_backup) as client:
                    offer = await premium_buy.fetch_offer(client)
            except premium_buy.PremiumBuyError as exc:
                if via_backup or exc.code != "PAYMENT_UNSUPPORTED":
                    raise
                account = await db.get(TgAccount, account.id)  # type: ignore[assignment]
                account.pay_via_backup = True  # Telegram refuses payments to the main session: from now on, the backup
                if not backup.payment_ready(account):
                    order = await db.get(PremiumOrder, order_id)  # type: ignore[assignment]
                    _not_ready(order, account)
                    await db.commit()
                    return "waiting for the backup"
                await db.commit()
                via_backup = True
                async with _premium_client(pool, account, via_backup) as client:
                    offer = await premium_buy.fetch_offer(client)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except Exception as exc:  # noqa: BLE001 - recorded for the panel
            return await _premium_error(ctx, db, order, account, exc)
        order = await db.get(PremiumOrder, order_id)  # type: ignore[assignment]
        order.amount, order.currency, order.provider = offer.amount, offer.currency, offer.provider
        order.tokenize_url, order.public_token, order.invoice_msg_id = (
            offer.tokenize_url,
            offer.public_token,
            offer.msg_id,
        )
        order.via_backup = via_backup
        if offer.supported:
            order.status = PremiumOrderStatus.READY
        elif offer.web_url:  # no card form of ours: the provider's own page, then "I paid - check" (ADR-055)
            order.status, order.verification_url, order.error_code = (
                PremiumOrderStatus.VERIFICATION,
                offer.web_url,
                "PAY_ON_PAGE",
            )
        else:  # a provider the card form is not built for: say so instead of failing at the payment
            premium_service.fail(order, "UNSUPPORTED_PROVIDER", offer.provider)
        await db.commit()
        return order.status.value


async def premium_pay(ctx: dict[str, Any], order_id: int) -> str:
    """Give the card token to the invoice's payment form. Never retried once the form was sent (no double charge)."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        found = await _premium_order(db, order_id, PremiumOrderStatus.PAYING)
        if found is None:
            return "noop"
        order, account = found
        invoice_msg_id = order.invoice_msg_id
        await db.commit()
        try:
            async with _premium_client(pool, account, order.via_backup) as client:
                token = await ctx["redis"].getdel(premium_service.token_key(order_id))
                if token is None or invoice_msg_id is None:
                    raise premium_buy.PremiumBuyError("TOKEN_EXPIRED", "The card token expired, start again")
                result = await premium_buy.pay(
                    client, invoice_msg_id, token.decode() if isinstance(token, bytes) else token
                )
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except Exception as exc:  # noqa: BLE001 - recorded for the panel
            return await _premium_error(ctx, db, order, account, exc)
        order = await db.get(PremiumOrder, order_id)  # type: ignore[assignment]
        if result.verification_url:
            order.status, order.verification_url = PremiumOrderStatus.VERIFICATION, result.verification_url
        else:
            order.status, order.attempts = PremiumOrderStatus.CHECKING, 0
        await db.commit()
        if order.status == PremiumOrderStatus.CHECKING:
            await queues.enqueue(ctx["redis"], "premium_check", order_id, account=order.account_id, _defer_by=5,
                                 _job_id=f"premium_check:{order_id}:0:{int(time.time())}")  # fmt: skip
        return order.status.value


async def premium_check(ctx: dict[str, Any], order_id: int) -> str:
    """Is Premium on the account yet? Looks a few times (the bank needs a moment), then gives the user a way on."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        found = await _premium_order(db, order_id, PremiumOrderStatus.CHECKING)
        if found is None:
            return "noop"
        order, account = found
        await db.commit()
        try:
            async with _premium_client(pool, account, order.via_backup) as client:
                has, until = await premium_buy.premium_until(client)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except Exception as exc:  # noqa: BLE001 - recorded for the panel
            return await _premium_error(ctx, db, order, account, exc)
        order = await db.get(PremiumOrder, order_id)  # type: ignore[assignment]
        account = await db.get(TgAccount, order.account_id)  # type: ignore[assignment]
        if has:
            premium_service.complete(db, order, account, until)
            if order.stop_renewal:  # ADR-056: the monthly renewal goes off at once
                order.renewal = "stopping"
                await db.commit()
                job_id = f"premium_stop:{order_id}:{int(time.time())}"
                await queues.enqueue(ctx["redis"], "premium_stop_renewal", order_id, account=order.account_id,
                                     _defer_by=10, _job_id=job_id)  # fmt: skip
        else:
            order.attempts += 1
            if order.attempts < premium_service.CHECK_ATTEMPTS:
                await db.commit()
                # Unique per round: a finished job id is kept by the queue for an hour, and a second "check" press
                # reusing it would never run (the order then stayed "checking" for good).
                job_id = f"premium_check:{order_id}:{order.attempts}:{int(time.time())}"
                await queues.enqueue(ctx["redis"], "premium_check", order_id, account=order.account_id,
                                     _defer_by=premium_service.CHECK_EVERY, _job_id=job_id)  # fmt: skip
                return "waiting"
            if order.verification_url:  # not confirmed in the bank yet: the user may confirm and check again
                page = premium_service.on_provider_page(order)
                order.status = PremiumOrderStatus.VERIFICATION
                order.error_code = "PAY_ON_PAGE" if page else "NOT_CONFIRMED_YET"
            else:
                premium_service.fail(order, "PREMIUM_NOT_VISIBLE", "Premium did not appear after the payment")
        await db.commit()
        return order.status.value


async def premium_stop_renewal(ctx: dict[str, Any], order_id: int) -> str:
    """Switch the monthly renewal of a paid Premium off: `/stop` to @PremiumBot from the session that paid (ADR-056)."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        found = await _premium_order(db, order_id, PremiumOrderStatus.PAID)
        if found is None:
            return "noop"
        order, account = found
        via_backup = order.via_backup
        await db.commit()
        try:
            async with _premium_client(pool, account, via_backup) as client:
                result = await premium_buy.stop_renewal(client)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except Exception as exc:  # noqa: BLE001 - recorded for the panel: the user can try again or do it by hand
            log.warning("Premium renewal of order %s not stopped: %s: %s", order_id, type(exc).__name__, exc)
            order = await db.get(PremiumOrder, order_id)  # type: ignore[assignment]
            order.renewal, order.renewal_note = "failed", (str(exc) or type(exc).__name__)[:500]
            await db.commit()
            return "failed"
        order = await db.get(PremiumOrder, order_id)  # type: ignore[assignment]
        order.renewal = "stopped" if result.stopped else "failed"
        order.renewal_note = result.note or None
        await db.commit()
        return order.renewal


async def join(ctx: dict[str, Any], item_id: int) -> str:
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        item = await db.get(JoinItem, item_id)
        if item is None:
            return "noop"
        account = await db.get(TgAccount, item.account_id)
        if account is None:
            return "no account"
        try:
            if account.status == AccountStatus.DEAD:  # the item fails at the check, nothing connects
                run = await run_join_item(db, item_id, None)  # type: ignore[arg-type]
            else:
                async with pool.client(account) as client:
                    run = await run_join_item(db, item_id, client)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except DEAD_SESSION_ERRORS:  # refused on connecting: the pool marked the account dead
            db.expunge_all()
            run = await run_join_item(db, item_id, None)  # type: ignore[arg-type]
            account = await db.get(TgAccount, item.account_id) or account
        if account.status == AccountStatus.DEAD:
            await pool.forget(account.id)
        if run.spam_check:
            trigger = "join" + (FLOOD_SUFFIX if run.spam_flood else "")
            await enqueue_spam_check(ctx["redis"], account.id, trigger)
        if run.sync_account:
            await queues.enqueue(ctx["redis"], "sync_chats", account.id, account=account.id,
                                 _job_id=f"sync_chats:{account.id}:{item.task_id}")  # fmt: skip
        return f"{run.result} {item.error_code or ''}".strip()


async def join_preview(ctx: dict[str, Any], preview_id: str) -> str:
    """Check the links of a panel preview with one account (title, type, members, folder chats); the panel polls."""
    pool: ClientPool = ctx["pool"]
    store = PreviewStore(ctx["redis"])
    state = await store.get(preview_id)
    if state is None:
        return "expired"
    async with SessionFactory() as db:
        account = await db.get(TgAccount, state.account_id)
    if account is None:
        return "no account"
    try:
        async with pool.client(account) as client:
            await run_preview(store, state, client)
    except AccountBusy as exc:
        raise Retry(defer=BUSY_RETRY_SECONDS) from exc
    return f"checked {len(state.entries)}"


def _saved_failure(exc: BaseException) -> dict[str, str]:
    if isinstance(exc, ImportError_):
        return {"error_code": "MESSAGE_NOT_FOUND", "error_text": str(exc)}
    info = classify_join_error(exc)  # FloodWait, dead session, network ... have the same codes as in joins
    return {"error_code": info.code, "error_text": info.message}


async def saved_list(ctx: dict[str, Any], result_id: str) -> str:
    """The latest Saved Messages of an account for the panel's "import a post" dialog (result in Redis)."""
    pool: ClientPool = ctx["pool"]
    store = ResultStore(ctx["redis"])
    data = await store.get("saved_list", result_id)
    if data is None:
        return "expired"
    async with SessionFactory() as db:
        account = await db.get(TgAccount, data["account_id"])
    if account is None:
        await store.finish("saved_list", result_id, "failed", error_code="NOT_FOUND")
        return "no account"
    try:
        async with pool.client(account) as client:
            items = await list_saved(client, 30)
    except AccountBusy as exc:
        raise Retry(defer=BUSY_RETRY_SECONDS) from exc
    except Exception as exc:  # noqa: BLE001 - reported to the panel with a code
        await store.finish("saved_list", result_id, "failed", **_saved_failure(exc))
        return f"failed {type(exc).__name__}"
    await store.finish(
        "saved_list",
        result_id,
        items=[{"message_id": i.message_id, "date": i.date.isoformat(), "preview": i.preview, "media": i.media}
               for i in items],
    )  # fmt: skip
    return f"{len(items)} items"


async def saved_import(ctx: dict[str, Any], result_id: str) -> str:
    """Turn one Saved Messages entry into a post (downloads its media); the panel polls for the post id."""
    pool: ClientPool = ctx["pool"]
    store = ResultStore(ctx["redis"])
    data = await store.get("saved_import", result_id)
    if data is None:
        return "expired"
    async with SessionFactory() as db:
        account = await db.get(TgAccount, data["account_id"])
        if account is None or account.user_id != data["user_id"]:
            await store.finish("saved_import", result_id, "failed", error_code="NOT_FOUND")
            return "no account"
        try:
            async with pool.client(account) as client:
                post = await import_saved_message(db, client, account.user_id, data["message_id"], data.get("title"))
            await db.commit()
        except AccountBusy as exc:
            await db.rollback()
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except Exception as exc:  # noqa: BLE001 - reported to the panel with a code
            await db.rollback()
            await store.finish("saved_import", result_id, "failed", **_saved_failure(exc))
            return f"failed {type(exc).__name__}"
        await store.finish("saved_import", result_id, post_id=post.id)
        return f"post {post.id}"


async def auto_reply_scan(ctx: dict[str, Any], account_id: int) -> str:
    """Answer the account's unread private chats with its campaign's auto-reply template (ADR-038)."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        assignment = (await auto_reply.assignments(db)).get(account_id)
        account = await db.get(TgAccount, account_id)
        template = await db.get(AutoReplyTemplate, assignment.template_id) if assignment else None
        if assignment is None or account is None or template is None:
            return "no template"
        if account.paused_until and account.paused_until > _now():
            return "account paused"
        await db.commit()  # no DB connection is held while waiting for the account
        try:
            async with pool.client(account, keep_alive=True) as client:
                result = await auto_reply.scan(db, client, account, template, assignment.campaign_id,
                                               inbox=Inbox(ctx["redis"], account_id),
                                               ai_semaphore=ctx["ai_semaphore"])  # fmt: skip
        except AccountBusy:
            return "busy"  # the next tick checks it again
        except tg_errors.FloodWaitError as exc:
            await ctx["redis"].set(auto_reply_key(account_id), 1, ex=exc.seconds + 60)
            return f"flood wait {exc.seconds} s"
        except (tg_errors.PeerFloodError, tg_errors.UserRestrictedError) as exc:
            await db.rollback()
            account = await db.get(TgAccount, account_id)
            assert account is not None
            code = "PEER_FLOOD" if isinstance(exc, tg_errors.PeerFloodError) else "ACCOUNT_RESTRICTED"
            account.status = AccountStatus.PAUSED
            account.paused_until = _now() + timedelta(hours=get_settings().spam_pause_hours)
            account.last_error = code
            account_event(db, account.id, AccountEventType.ERROR, code=code, during="auto_reply")
            await db.commit()
            await enqueue_spam_check(ctx["redis"], account.id, "auto_reply")
            return f"restricted {code}"
        except DEAD_SESSION_ERRORS as exc:
            await db.rollback()
            await mark_dead(account_id, exc)
            await pool.forget(account_id)
            return f"dead {type(exc).__name__}"
    return f"sent={result.sent} skipped={result.skipped} failed={result.failed} waiting={result.waiting}"


def auto_reply_key(account_id: int) -> str:
    """Set while the account's next auto-reply check is not due yet."""
    return f"auto_reply:next:{account_id}"


async def _auto_reply_tick(ctx: dict[str, Any], db: Any, now: datetime) -> int:
    """Queue a check of every answering account every AUTO_REPLY_SCAN_MIN..MAX seconds (spread, ADR-038)."""
    settings = get_settings()
    queued = 0
    for account_id in await auto_reply.assignments(db):
        low = settings.auto_reply_scan_min_seconds
        pause = random.randint(low, max(low, settings.auto_reply_scan_max_seconds))
        if not await ctx["redis"].set(auto_reply_key(account_id), 1, ex=pause, nx=True):
            continue
        job_id = f"auto_reply:{account_id}:{int(now.timestamp())}"
        job = await queues.enqueue(ctx["redis"], "auto_reply_scan", account_id, account=account_id, _job_id=job_id)
        queued += job is not None
    return queued


async def chat_activity_check(ctx: dict[str, Any], check_id: str) -> str:
    """Measure the chats of an activity check (ADR-039): every account takes its own chats, side by side, each in the
    worker process of the account (ADR-068)."""
    state = await chat_activity.CheckStore(ctx["redis"]).get(check_id)
    if state is None:
        return "expired"
    accounts = list(dict.fromkeys(account_id for account_id, _ in state.pairs))
    for account_id in accounts:
        await queues.enqueue(ctx["redis"], "chat_activity_account", check_id, account_id, account=account_id,
                             _job_id=f"chat_activity:{check_id}:{account_id}")  # fmt: skip
    return f"accounts={len(accounts)}"


async def chat_activity_account(ctx: dict[str, Any], check_id: str, account_id: int) -> str:
    """One account's part of an activity check. A failure fails the account's chats only; the others go on."""
    pool: ClientPool = ctx["pool"]
    store = chat_activity.CheckStore(ctx["redis"])
    state = await store.get(check_id)
    if state is None:
        return "expired"
    chat_ids = [chat_id for owner, chat_id in state.pairs if owner == account_id]
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        try:
            if account is None:
                code = "NOT_FOUND"
            else:
                async with pool.client(account) as client:
                    await chat_activity.run_account(db, store, check_id, client, account_id, chat_ids)
                return "done"
        except AccountBusy:
            code = "ACCOUNT_BUSY"
        except DEAD_SESSION_ERRORS:
            code = "ACCOUNT_DEAD"
        except Exception:  # noqa: BLE001 - network trouble: this account's chats fail, the others go on
            log.exception("Activity check %s, account %s", check_id, account_id)
            code = "NETWORK"

    def fail(current: chat_activity.CheckState) -> None:
        failed = min(len(chat_ids), current.total - current.done - current.failed)
        current.failed += failed
        current.errors[code] = current.errors.get(code, 0) + failed
        current.finished = current.done + current.failed >= current.total

    await store.update(check_id, fail)
    return f"failed {code}"


async def account_access(ctx: dict[str, Any], kind: str, result_id: str) -> str:
    """Telegram codes, sessions or ending a session for the panel (ADR-034); the result goes to Redis."""
    pool: ClientPool = ctx["pool"]
    store = ResultStore(ctx["redis"])
    data = await store.get(kind, result_id)
    if data is None:
        return "expired"
    async with SessionFactory() as db:
        account = await db.get(TgAccount, data["account_id"])
        if account is None:
            await store.finish(kind, result_id, "failed", error_code="NOT_FOUND")
            return "no account"
        try:
            async with pool.client(account) as client:
                fields = await run_access(db, client, account, kind, data)
            await db.commit()
        except AccountBusy as exc:
            await db.rollback()
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except AccessError as exc:
            await db.rollback()
            await store.finish(kind, result_id, "failed", error_code=exc.code, error_text=str(exc))
            return f"refused {exc.code}"
        except Exception as exc:  # noqa: BLE001 - reported to the panel with a code
            await db.rollback()
            await store.finish(kind, result_id, "failed", **_saved_failure(exc))
            return f"failed {type(exc).__name__}"
    await store.finish(kind, result_id, **fields)
    return f"{kind} done"


async def sync_chats(ctx: dict[str, Any], account_id: int) -> str:
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        if account is None:
            return "no account"
        try:
            async with pool.client(account) as client:
                result = await sync_account_chats(db, account, client)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except AccountError as exc:
            return f"error: {exc}"
        except DEAD_SESSION_ERRORS as exc:  # refused on connecting: the pool marked the account dead
            return f"dead {type(exc).__name__}"
        return f"added={result.added} left={result.left}"


async def account_import(ctx: dict[str, Any], item_id: int) -> str:
    """Connect one session of a bulk import; the result is stored on the item (the panel polls the batch)."""
    async with SessionFactory() as db:
        return await account_imports.run_item(db, item_id)


async def account_refresh(ctx: dict[str, Any], account_id: int) -> str:
    """Check that the session is alive and update username, name and Premium (dead -> status `dead`)."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        if account is None or account.status == AccountStatus.DISCONNECTED:
            return "noop"
        frozen = None
        try:
            async with pool.client(account) as client:
                await refresh_account(db, account, client)
                if account.status != AccountStatus.DEAD:  # "Refresh" also tells a frozen account (ADR-065)
                    frozen = await _read_freeze(client, account_id)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except DEAD_SESSION_ERRORS as exc:  # refused on connecting: the pool marked the account dead
            return f"dead {type(exc).__name__}"
        if account.status == AccountStatus.DEAD:
            await pool.forget(account.id)
        elif frozen is not None:
            await _apply_freeze(db, account, frozen)
            await db.commit()
        return account.status.value


async def _read_freeze(client: Any, account_id: int) -> freeze.FreezeInfo | None:
    """The freeze state from the app config; None when it could not be read (nothing is concluded then)."""
    try:
        return await freeze.read(client)
    except Exception as exc:  # noqa: BLE001 - network, a refused config: looked at again later
        log.info("Freeze state of account %s not read: %s", account_id, exc)
        return None


async def _apply_freeze(db: Any, account: TgAccount, info: freeze.FreezeInfo) -> str:
    """Apply the app config; a new freeze hands the queued sends to other accounts, an unfreeze releases them.
    Caller commits."""
    result = await freeze.apply(db, account, info)
    if result == "new":
        await hand_over_account_sends(db, account.id, freeze.FROZEN)
    elif result == "unfrozen":
        await release_waiting(db, account.id)
    return result


async def mark_frozen(account_id: int, code: str, during: str, redis: Any) -> bool:
    """A request of the account was refused because Telegram froze it (ADR-065): mark it at once, hand its queued
    sends to other accounts, then read the dates and the appeal link from Telegram (`freeze_check`). The account row
    is locked, so two reports at once give one incident. True for a new freeze."""
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id, with_for_update=True)
        if account is None:
            return False
        new = freeze.mark(db, account, during=during, code=code)
        if new:
            await hand_over_account_sends(db, account_id, freeze.FROZEN)
        await db.commit()
    if new:
        window = int(_now().timestamp() // 600)
        await queues.enqueue(redis, "freeze_check", account_id, account=account_id,
                             _job_id=f"freeze_check:{account_id}:{window}", _defer_by=5)  # fmt: skip
    return new


async def freeze_check(ctx: dict[str, Any], account_id: int) -> str:
    """Read the account's app config once, right after a freeze error (ADR-065): when it was frozen, when it will be
    deleted, the appeal link. Never again by itself: "Refresh" and the @SpamBot check read it when the user asks."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        if account is None or account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
            return "noop"
        await db.commit()
        try:
            async with pool.client(account, urgent=True) as client:
                info = await freeze.read(client)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except DEAD_SESSION_ERRORS as exc:  # the pool marked it dead
            return f"dead {type(exc).__name__}"
        except Exception as exc:  # network, proxy: a few more tries (arq's max_tries), nothing is concluded
            raise Retry(defer=120) from exc
        db.expunge_all()
        account = await db.get(TgAccount, account_id, with_for_update=True)
        if account is None:
            return "no account"
        result = await _apply_freeze(db, account, info)
        await db.commit()
        return result


async def spam_check(ctx: dict[str, Any], account_id: int, trigger: str) -> str:
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        if account is None or account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
            return "noop"
        if not should_ask(account, trigger):
            return "skipped: SpamBot said free recently"
        await db.commit()  # release the DB connection while waiting for the account and SpamBot
        dead: str | None = None
        answered = False  # SpamBot really answered (not an error / no reply): its text may go to the AI
        try:
            async with pool.client(account) as client:
                try:
                    check = await ask_spambot(client)
                    answered = check.text != NO_REPLY
                except DEAD_SESSION_ERRORS as exc:
                    dead, check = type(exc).__name__, SpamCheck(SpamStatus.UNKNOWN, None, type(exc).__name__)
                except tg_errors.FloodWaitError as exc:  # messaging SpamBot is limited too: try again after it
                    await enqueue_spam_check(ctx["redis"], account_id, trigger, exc.seconds + FLOOD_CHECK_MARGIN)
                    return f"deferred {exc.seconds} s (FloodWait on SpamBot)"
                except Exception as exc:  # noqa: BLE001 - network, bot unavailable: no clear answer
                    check = SpamCheck(SpamStatus.UNKNOWN, None, f"{type(exc).__name__}: {exc}")
                frozen = None if dead else await _read_freeze(client, account_id)  # SpamBot may say "frozen" too
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        db.expunge_all()
        account = await db.get(TgAccount, account_id)
        if account is None:
            return "no account"
        if dead:
            account_event(db, account.id, AccountEventType.STATUS_CHANGED, old=account.status, new="dead")
            account.status, account.last_error = AccountStatus.DEAD, dead
            await pool.forget(account.id)
        elif answered and check.status == SpamStatus.UNKNOWN:  # a language / wording the keywords do not know
            check = await _spam_check_by_ai(ctx, db, account, check)
        if apply_spam_check(db, account, check, trigger):
            await release_waiting(db, account.id)
        if frozen is not None:
            await _apply_freeze(db, account, frozen)
        if check.status in (SpamStatus.BLOCKED, SpamStatus.LIMITED) and account.status == AccountStatus.PAUSED:
            # it cannot write for long: other accounts of the chats take its queued sends
            await hand_over_account_sends(db, account.id, account.last_error or "SPAM_BLOCK")
        await db.commit()
        return f"{check.status.value} until={check.until.isoformat() if check.until else '-'}"


async def _spam_check_by_ai(ctx: dict[str, Any], db: Any, account: TgAccount, check: SpamCheck) -> SpamCheck:
    """The AI reads a SpamBot text the keywords missed (spam_ai.py); on an AI failure the answer stays unknown."""
    try:
        async with ctx["ai_semaphore"]:
            result, usage, model = await classify_spambot_reply(check.text)
    except AiError as exc:
        log.warning("SpamBot answer of account %s not classified by AI: %s", account.id, exc.code)
        return check
    await record_usage(db, account.user_id, "spam_check", model, usage)  # not in the user's AI limit
    return SpamCheck(result.status, result.until, check.text, by_ai=True)


async def leave_chat(ctx: dict[str, Any], account_id: int, chat_id: int, reason: str = "manual") -> str:
    """Leave a chat: "auto" after repeated "write forbidden" errors (only if the owner enabled it), or on request."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        if account is None or account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
            return "noop"
        try:
            async with pool.client(account) as client:
                auto = reason in ("auto", "auto_rights")  # "auto_rights": our own check of the stored rights said no
                result = await leave_chats_service(db, client, account, chat_id, reason="auto" if auto else reason,
                                                   actor_user_id=None if auto else account.user_id, auto=auto,
                                                   verify_rights=reason == "auto_rights")  # fmt: skip
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except tg_errors.FloodWaitError as exc:  # leaving waits as long as Telegram asks instead of being dropped
            raise Retry(defer=(wait_seconds(exc) or 60) + 5) from exc
        return f"{result.status} {result.reason or ''}".strip()


async def leave_folder(ctx: dict[str, Any], account_id: int, folder_id: int, leave_chats: bool = True) -> str:
    """Leave a folder of the account (ADR-041); a shared folder takes the account out of its groups in one request."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        if account is None or account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
            return "noop"
        try:
            async with pool.client(account) as client:
                result = await leave_folder_service(db, client, account, folder_id, leave_chats=leave_chats,
                                                    actor_user_id=account.user_id)  # fmt: skip
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except tg_errors.FloodWaitError as exc:
            raise Retry(defer=(wait_seconds(exc) or 60) + 5) from exc
        return f"{result.status} {result.chats_left}".strip()


async def folder_link(ctx: dict[str, Any], account_id: int, folder_id: int) -> str:
    """Make a share link of a folder of the account (from "Chats and groups" -> "Folders")."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        folder = await db.get(AccountFolder, folder_id)
        if account is None or folder is None or folder.account_id != account_id:
            return "noop"
        try:
            async with pool.client(account) as client:
                url = await create_folder_link_service(db, client, account, folder)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except tg_errors.FloodWaitError as exc:
            raise Retry(defer=(wait_seconds(exc) or 60) + 5) from exc
        except FolderLinkError as exc:
            return f"failed {exc.code}"
        except tg_errors.RPCError as exc:  # e.g. a private group the account may not invite to
            return f"failed {getattr(exc, 'message', None) or type(exc).__name__}"
        return url


async def folder_share_owner(ctx: dict[str, Any], account_id: int, folder_id: int) -> str:
    """The owner of a shared folder puts every chat of it into its links ("update on all accounts")."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        folder = await db.get(AccountFolder, folder_id)
        if account is None or folder is None or folder.account_id != account_id:
            return "noop"
        try:
            async with pool.client(account) as client:
                count = await refresh_folder_links(db, client, account, folder)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except tg_errors.FloodWaitError as exc:
            raise Retry(defer=(wait_seconds(exc) or 60) + 5) from exc
        except FolderLinkError as exc:
            return f"failed {exc.code}"
        except tg_errors.RPCError as exc:
            return f"failed {getattr(exc, 'message', None) or type(exc).__name__}"
        return f"link has {count} chats"


async def folder_share_pull(ctx: dict[str, Any], account_id: int, folder_id: int) -> str:
    """Another account with the shared folder joins the chats added to it since (one request), then re-syncs."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        folder = await db.get(AccountFolder, folder_id)
        if account is None or folder is None or folder.account_id != account_id:
            return "noop"
        try:
            async with pool.client(account) as client:
                joined = await pull_folder_updates(client, folder)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except tg_errors.FloodWaitError as exc:
            raise Retry(defer=(wait_seconds(exc) or 60) + 5) from exc
        except tg_errors.RPCError as exc:
            return f"failed {getattr(exc, 'message', None) or type(exc).__name__}"
        if joined:
            await queues.enqueue(ctx["redis"], "sync_chats", account.id, account=account.id,
                                 _job_id=f"sync_chats:{account.id}:folder:{folder.id}")  # fmt: skip
        return f"joined {joined}"


class _PooledClient:
    """Sends each request through the pool: the account is taken for that one request only, so a long search does not
    hold up the sends of the account between its requests."""

    def __init__(self, pool: ClientPool, account: TgAccount) -> None:
        self._pool, self._account = pool, account

    async def __call__(self, request: Any) -> Any:
        async with self._pool.client(self._account) as client:
            return await client(request)


async def _fail_search(db: Any, search: DiscoverySearch, code: str, text: str) -> None:
    search.status, search.stage, search.error_code, search.error_text = (
        DiscoveryStatus.FAILED,
        "failed",
        code,
        text[:500],
    )
    search.finished_at = _now()
    await db.commit()


async def discovery_search(ctx: dict[str, Any], search_id: int) -> str:
    """Topic group search (ADR-042): queries by the AI, Telegram search, liveness from the public history, ranking."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        search = await db.get(DiscoverySearch, search_id)
        if search is None or search.status not in (DiscoveryStatus.QUEUED, DiscoveryStatus.RUNNING):
            return "noop"
        account = await db.get(TgAccount, search.account_id)
        if account is None or account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
            await _fail_search(db, search, "ACCOUNT_NOT_ACTIVE", "The account is not connected")
            return "failed ACCOUNT_NOT_ACTIVE"
        key = discovery_service.FLOOD_KEY.format(account_id=account.id)
        try:
            cache = DiscoveryCache(ctx["redis"], account.id, refresh=not search.use_cache)
            collected = await tg_discovery.run_search(
                db,
                _PooledClient(pool, account),
                search,
                cache=cache,  # type: ignore[arg-type]
            )
        except tg_discovery.SearchFailed as exc:
            if exc.seconds:
                await ctx["redis"].set(key, "1", ex=exc.seconds + 5)
            await _fail_search(db, search, exc.code, exc.text)
            return f"failed {exc.code}"
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except tg_errors.FloodWaitError as exc:
            await ctx["redis"].set(key, "1", ex=exc.seconds + 5)
            await _fail_search(db, search, "FLOOD_WAIT", f"Telegram asked to wait {exc.seconds} s")
            return "failed FLOOD_WAIT"
        except DEAD_SESSION_ERRORS as exc:
            await _fail_search(db, search, "ACCOUNT_DEAD", type(exc).__name__)
            return "failed ACCOUNT_DEAD"
        except Exception as exc:  # noqa: BLE001 - the user sees a failed search, the log has the trace
            log.exception("Topic search %s failed", search_id)
            await db.rollback()
            await _fail_search(db, search, "UNEXPECTED", f"{type(exc).__name__}: {exc}")
            return "failed UNEXPECTED"
        if collected.flood_seconds:
            await ctx["redis"].set(key, "1", ex=collected.flood_seconds + 5)
        return f"done {search.found_total}"


async def collection_step(ctx: dict[str, Any], collection_id: int) -> str:
    """The next step of a collection (ADR-042): the lead account has joined -> make the folders and give the other
    accounts the share links to join; those joins are done -> finished."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        collection = await db.get(GroupCollection, collection_id)
        if collection is None or collection.status not in (
            CollectionStatus.JOINING,
            CollectionStatus.BUILDING,
            CollectionStatus.SHARING,
        ):
            return "noop"
        if collection.status == CollectionStatus.SHARING:
            collection.status, collection.finished_at = CollectionStatus.DONE, _now()
            await db.commit()
            return "done"

        async def fail(code: str, text: str) -> str:
            collection.status, collection.error_code, collection.error_text = CollectionStatus.FAILED, code, text[:500]
            collection.finished_at = _now()
            await db.commit()
            return f"failed {code}"

        account = await db.get(TgAccount, collection.lead_account_id)
        if account is None or account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
            return await fail("ACCOUNT_NOT_ACTIVE", "The account is not connected")
        collection.status = CollectionStatus.BUILDING
        await db.commit()
        try:
            async with pool.client(account) as client:
                built = await build_folders(db, client, account, collection)
        except AccountBusy as exc:
            collection.status = CollectionStatus.JOINING
            await db.commit()
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except tg_errors.FloodWaitError as exc:
            collection.status = CollectionStatus.JOINING
            await db.commit()
            raise Retry(defer=(wait_seconds(exc) or 60) + 5) from exc
        except BuildFailed as exc:
            return await fail(exc.code, exc.text)
        except DEAD_SESSION_ERRORS as exc:
            return await fail("ACCOUNT_DEAD", type(exc).__name__)
        except Exception as exc:  # noqa: BLE001
            log.exception("Collection %s: folders not built", collection_id)
            await db.rollback()
            return await fail("UNEXPECTED", f"{type(exc).__name__}: {exc}")
        # The folder list in the service is refreshed by the chats sync: without it the folder just made (or filled)
        # is missing from "Add to an existing folder" until the periodic sync, 12-24 h later.
        await queues.enqueue(ctx["redis"], "sync_chats", account.id, account=account.id, _defer_by=5,
                             _job_id=f"sync_chats:{account.id}:collection:{collection_id}")  # fmt: skip
        others = collection.account_ids[1:]
        if built.note:
            collection.error_code = built.note  # a note, not a failure: some folders / links are missing
            if built.note == "FOLDER_FULL":
                collection.error_text = str(built.skipped)  # how many groups did not fit into the existing folder
        if others:
            all_linked = all(f["link"] for f in built.folders)  # no link in an existing folder: groups one by one
            links = (
                [f["link"] for f in built.folders]
                if all_linked
                else [f"@{c['username']}" for c in collection.chats]  # no share link: they join the groups one by one
            )
            if all_linked:  # a folder link does not add a channel's discussion group: channels by @username too
                links += [f"@{c['username']}" for c in collection.chats if c.get("channel")]
            try:
                task = await create_join_task(db, collection.user_id, others, links)
            except JoinTaskError as exc:
                collection.error_code, collection.error_text = "SHARE_REJECTED", str(exc)[:500]
            else:
                collection.share_task_id, collection.status = task.id, CollectionStatus.SHARING
                await db.commit()
                return f"sharing {len(built.folders)}"
        collection.status, collection.finished_at = CollectionStatus.DONE, _now()
        await db.commit()
        return f"done {len(built.folders)}"


async def _profile_job(ctx: dict[str, Any], account_id: int, work: Any) -> str:
    """One Telegram step on an account's profile: busy accounts wait, a FloodWait waits it out, the rest is a result."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        if account is None or account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
            return "noop"
        try:
            async with pool.client(account, urgent=True) as client:
                return await work(db, client, account)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except tg_errors.FloodWaitError as exc:
            raise Retry(defer=(wait_seconds(exc) or 60) + 5) from exc
        except DEAD_SESSION_ERRORS as exc:
            return f"failed {type(exc).__name__}"
        except Exception as exc:  # noqa: BLE001 - recorded in the log, the panel shows the old state
            log.exception("Profile step of account %s failed", account_id)
            return f"failed {type(exc).__name__}"


async def account_photos_clear(ctx: dict[str, Any], account_id: int) -> str:
    """Delete all profile photos of the account."""

    async def work(db: Any, client: Any, account: TgAccount) -> str:
        count = await account_privacy.clear_photos(client)
        account_card.forget_photos(account)
        account_event(db, account.id, AccountEventType.PHOTOS_CLEARED, count=count)
        await db.commit()
        return f"cleared {count}"

    return await _profile_job(ctx, account_id, work)


async def account_privacy_job(
    ctx: dict[str, Any], account_id: int, hide_phone: bool | None = None, block_calls: bool | None = None
) -> str:
    """Hide the phone number / forbid calls (or put them back), then remember what Telegram really has."""

    async def work(db: Any, client: Any, account: TgAccount) -> str:
        hidden, blocked = await account_privacy.run(db, client, account, hide_phone=hide_phone, block_calls=block_calls)
        return f"phone_hidden={hidden} calls_blocked={blocked}"

    return await _profile_job(ctx, account_id, work)


async def backup_session_create(ctx: dict[str, Any], account_id: int, replace: bool = False) -> str:
    """Make the backup session of a working account from its main session (ADR-043)."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        if account is None or account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
            return "noop"
        if not replace and not backup.needs_new_backup(account):
            return "exists"
        try:
            async with pool.client(account) as client:
                confirmed = await backup.create_backup(db, client, account)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except tg_errors.FloodWaitError as exc:
            account.backup_error = "FLOOD_WAIT"
            account.backup_due_at = _now() + timedelta(seconds=(wait_seconds(exc) or 60) + 60)
            await db.commit()
            return "flood wait"
        except backup.BackupError as exc:
            account.backup_error = exc.code
            # MAIN_TOO_YOUNG: Telegram lets only a day-old session confirm the new one - `tick` comes back then.
            wait = timedelta(seconds=exc.retry_after) if exc.retry_after else backup.RETRY_AFTER_FAILURE
            account.backup_due_at = _now() + wait
            await db.commit()
            return f"failed {exc.code}"
        except DEAD_SESSION_ERRORS as exc:  # the main session is gone: the failover step takes it from here
            account.backup_error = "ACCOUNT_DEAD"
            await db.commit()
            return f"failed {type(exc).__name__}"
        except Exception as exc:  # noqa: BLE001 - recorded for the panel, the trace is in the log
            log.exception("Backup session of account %s not made", account_id)
            await db.rollback()
            account = await db.get(TgAccount, account_id)
            if account is not None:
                account.backup_error = "UNEXPECTED"
                account.backup_due_at = _now() + backup.RETRY_AFTER_FAILURE
                await db.commit()
            return f"failed {type(exc).__name__}"
        return f"created confirmed={confirmed}"


async def backup_session_check(ctx: dict[str, Any], account_id: int) -> str:
    """The daily look at a backup: alive? confirmed yet? A lost one is made again if the last one lived long enough."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        if account is None or not backup.has_backup(account):
            return "noop"
        try:
            async with pool.client(account) as client:
                alive = await backup.check_backup(db, account, main=client)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except tg_errors.FloodWaitError:
            return "flood"
        except DEAD_SESSION_ERRORS:  # the main one is gone: the failover step decides
            return "main dead"
        return "alive" if alive else "lost, a new one is planned"  # `lost` set when; `tick` makes it (ADR-055)


async def session_failover(ctx: dict[str, Any], account_id: int) -> str:
    """The main session is dead and a backup exists: the backup takes over, then a new backup is made (ADR-043)."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        if account is None or account.status != AccountStatus.DEAD or not backup.has_backup(account):
            return "noop"
        try:
            ok = await backup.failover(db, account)
        except (ConnectionError, OSError, TimeoutError, tg_errors.FloodWaitError) as exc:
            raise Retry(defer=120) from exc  # no verdict about the backup: try again soon
        await pool.forget(account_id)  # the pool may still hold the dead connection
        if not ok:
            return "backup lost"
        log.warning("Account %s: the backup session took over", account_id)
        return "failed over"


async def backup_session_drop(ctx: dict[str, Any], account_id: int, auth_hash: int) -> str:
    """End a removed backup in Telegram, from the main session (best effort)."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        if account is None or account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
            return "noop"
        try:
            async with pool.client(account) as client:
                ended = await backup.end_in_telegram(client, auth_hash)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except (tg_errors.FloodWaitError, *DEAD_SESSION_ERRORS):
            return "not ended"
        return "ended" if ended else "not ended"


async def profile_apply(ctx: dict[str, Any], item_id: int) -> str:
    """Apply one account's profile change of a bulk profile batch."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        item = await db.get(ProfileItem, item_id)
        account = await db.get(TgAccount, item.account_id) if item else None
        if item is None or account is None:
            return "noop"
        try:
            async with pool.client(account) as client:
                result = await profiles.apply_item(db, item_id, client)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        if account.status == AccountStatus.DEAD:
            await pool.forget(account.id)
        return result


async def campaign_ai_posts(ctx: dict[str, Any], campaign_id: int) -> str:
    """Generate AI posts ahead for a campaign (ADR-015): to approve, or ready at once in auto mode."""
    async with SessionFactory() as db:
        return await ai_campaign.fill_campaign(db, campaign_id)


async def interaction_step(ctx: dict[str, Any], member_id: int) -> str:
    # One step of a member at a time, even if the tick queued it twice (e.g. the partner was woken up meanwhile).
    lock = ctx["redis"].lock(f"interaction:member:{member_id}", timeout=900, blocking=False)
    if not await lock.acquire():
        return "busy"
    try:
        async with SessionFactory() as db:
            return await interaction_scheduler.run_step(
                db,
                member_id,
                ctx["pool"],
                activity_runner=ctx["activity_runner"],
                limiter=ctx["reaction_limiter"],
                ai_semaphore=ctx["ai_semaphore"],
                spam_reporter=ctx["spam_reporter"],
            )
    except AccountBusy as exc:
        raise Retry(defer=BUSY_RETRY_SECONDS) from exc
    finally:
        with contextlib.suppress(LockError):
            await lock.release()


async def catalog_check(ctx: dict[str, Any], entry_ids: list[int]) -> dict[str, int]:
    """Check catalog links (ADR-031) with active service accounts picked at random (services/catalog.check_links)."""
    async with SessionFactory() as db:
        links = {e.id: e.link for e in await db.scalars(select(CatalogEntry).where(CatalogEntry.id.in_(entry_ids)))}
        accounts = await catalog.pick_checkers(db, catalog.SPARE_CHECKERS) if links else []
        await db.commit()
    if not links:
        return {"checked": 0, "left": 0}
    result = await catalog.check_links(ctx["pool"], links, accounts) if accounts else None
    left = result.left if result else dict.fromkeys(links, catalog.NO_CHECKER)
    now = _now()
    async with SessionFactory() as db:
        for entry_id, preview, error in result.done if result else []:
            if (entry := await db.get(CatalogEntry, entry_id)) is not None:
                catalog.apply_check(entry, preview, error, now)
        for entry_id, reason in left.items():
            if (entry := await db.get(CatalogEntry, entry_id)) is not None:
                catalog.mark_unchecked(entry, reason)
        await db.commit()
    return {"checked": len(result.done) if result else 0, "left": len(left)}


async def owner_task_prepare(ctx: dict[str, Any], run_id: int) -> str:
    """AI texts for every account of a run of a global owner task, then its items are queued at once (ADR-036)."""
    async with SessionFactory() as db:
        result = await owner_texts.prepare_run(db, run_id)
        now = _now()
        await _enqueue_owner_items(ctx, db, await owner_tasks.due_items(db, now, ENQUEUE_AHEAD, ENQUEUE_BATCH), now)
        await db.commit()
        return result


async def owner_task_item(ctx: dict[str, Any], item_id: int) -> str:
    """One account of a global owner task: an urgent use of the account, ahead of its own work (ADR-036)."""
    pool: ClientPool = ctx["pool"]
    async with SessionFactory() as db:
        item = await db.get(OwnerTaskItem, item_id)
        if item is None or item.status not in (OwnerItemStatus.PENDING, OwnerItemStatus.RETRY):
            return "noop"
        task = await db.get(OwnerTask, item.task_id)
        account = await db.get(TgAccount, item.account_id)
        if task is None or account is None:
            return "noop"
        if task.status != OwnerTaskStatus.ACTIVE:
            return f"task {task.status.value}"  # paused: the item waits; stopped: it was closed
        now = _now()
        reason = owner_tasks.skip_reason(account, now)
        if reason is not None:
            item.status, item.error_code = OwnerItemStatus.SKIPPED, reason
            await owner_tasks.close_run_if_finished(db, item.run_id, now)
            await db.commit()
            return f"skipped {reason}"
        if owner_tasks.telegram_pause(account, now):  # FloodWait: send when it is over (the run's deadline applies)
            item.status, item.scheduled_at = OwnerItemStatus.RETRY, account.paused_until
            await db.commit()
            return "waits for the account's pause"
        await db.commit()
        try:
            async with pool.client(account, send=True, urgent=True, keep_alive=True) as client:
                db.expunge_all()  # the owner may have stopped the task meanwhile: read fresh rows
                item = await db.get(OwnerTaskItem, item_id)
                task = await db.get(OwnerTask, item.task_id) if item else None
                account = await db.get(TgAccount, account.id)
                if item is None or task is None or account is None:
                    return "noop"
                if task.status != OwnerTaskStatus.ACTIVE or item.status not in (
                    OwnerItemStatus.PENDING,
                    OwnerItemStatus.RETRY,
                ):
                    return "stopped"
                outcome = await owner_sender.deliver(db, item, task, account, client)
        except AccountBusy as exc:
            raise Retry(defer=BUSY_RETRY_SECONDS) from exc
        except DEAD_SESSION_ERRORS as exc:  # the session died on connecting: never try it again
            await pool.forget(account.id)
            return await owner_sender.session_dead(db, item_id, account.id, exc)
        if outcome.account_dead:
            await pool.forget(account.id)
        if outcome.spam_check:
            await enqueue_spam_check(ctx["redis"], account.id, "publish" + (FLOOD_SUFFIX if outcome.spam_flood else ""))
        if item.joined:  # the account joined the target: its chat list follows
            job_id = f"sync_chats:{account.id}:owner:{item.run_id}"
            await queues.enqueue(ctx["redis"], "sync_chats", account.id, account=account.id, _job_id=job_id)
        return f"{outcome.status.value} {outcome.code or ''}".strip()


async def ai_chats_cleanup(ctx: dict[str, Any]) -> int:
    """AI campaign chats are kept for 30 days (ADR-035)."""
    async with SessionFactory() as db:
        return await delete_old_ai_chats(db)


async def problems_scan(ctx: dict[str, Any]) -> dict[str, int]:
    """Open / refresh / close the automatic problems (ADR-025); every 5 minutes."""
    async with SessionFactory() as db:
        opened, resolved = await reconcile_problems(db, _now())
        await db.commit()
    return {"opened": opened, "resolved": resolved}


async def health_snapshot(ctx: dict[str, Any]) -> dict[str, int]:
    """Account health rating (ADR-063): today's snapshot of every living account, and the labels of the snapshots whose
    week has passed; every 3 hours (the latest snapshot of the day is the one kept)."""
    async with SessionFactory() as db:
        rated = await take_snapshots(db, _now())
        labelled = await label_snapshots(db, _now())
        await db.commit()
    return {"rated": rated, "labelled": labelled}


async def health_train(ctx: dict[str, Any]) -> str:
    """Weekly: learn the health model again from the labelled snapshots (ADR-063); the new version is used only if
    it predicts the newest days better."""
    async with SessionFactory() as db:
        result = await train_health(db, _now())
        await db.commit()
    return "not enough data" if result is None else f"{result.version}: {result.note}"


async def billing_expiry(ctx: dict[str, Any]) -> dict[str, int]:
    """Pause campaigns and interaction groups of users whose subscription and grace period are over (ADR-026)."""
    if not get_settings().billing_enforce:
        return {"campaigns": 0, "groups": 0}
    async with SessionFactory() as db:
        campaigns, groups = await pause_expired(db, _now())
        await db.commit()
    return {"campaigns": campaigns, "groups": groups}


async def billing_sync(ctx: dict[str, Any]) -> dict[str, int]:
    """Ask Crypto Pay and Payou about unpaid invoices: the safety net for missed webhooks and for setups without a
    public URL."""
    paid = 0
    token = get_settings().cryptobot_token
    if token is not None and token.get_secret_value():
        async with SessionFactory() as db:
            waiting = await pending_payments(db)
            try:
                paid += await sync_invoices(db, CryptoPayClient.from_settings(), waiting)
                await db.commit()
            except CryptoPayError as exc:
                log.warning("Payment sync failed: %s", exc)
    if payou.configured():
        async with SessionFactory() as db:
            waiting = await pending_payments(db, provider=payou.PROVIDER)
            if waiting:
                paid += await sync_payou(db, payou.PayouClient.from_settings(), waiting)
                await db.commit()
    return {"paid": paid}


async def tick(ctx: dict[str, Any]) -> dict[str, int]:
    now = _now()
    planned = enqueued = joins = interactions = 0
    async with SessionFactory() as db:
        paused = await maintenance_on(db)  # the owner paused all sends (ADR-027)
        ended = await end_expired_campaigns(db, now)  # the end time stops a campaign at once, queue included
        if ended:
            log.info("Campaigns ended by their end time: %s", ended)
        await db.commit()
        for campaign in await due_campaigns(db, now):
            if paused and campaign.schedule_type == ScheduleType.ONCE:
                continue  # a one-time run is not lost: it waits for the end of maintenance
            result = await plan_campaign(db, campaign, now, maintenance=paused)
            if result.skipped:
                log.info("Campaign %s skipped targets: %s", campaign.id, result.skipped)
        await db.commit()
        if not paused:  # due chats become sends as the accounts get free (ADR-040)
            planned = (await dispatch(db, now)).created
            await db.commit()

        due = await db.scalars(
            select(Publication)
            .where(
                or_(
                    Publication.status == PublicationStatus.RETRY,
                    Publication.status == PublicationStatus.PENDING,
                ),
                Publication.scheduled_at <= now + ENQUEUE_AHEAD,
                not_in_flight(Publication.send_started_at, now),  # its job is alive (ADR-067)
            )
            .order_by(Publication.scheduled_at)
            .limit(ENQUEUE_BATCH)
        )
        for pub in due:
            job = await queues.enqueue(ctx["redis"], "publish", pub.id, account=pub.account_id,
                                       _job_id=publication_job_id(pub))  # fmt: skip
            if job is None and pub.updated_at < now - REENQUEUE_AFTER:
                # previous job for this attempt finished without changing the row (e.g. crash): force a new attempt id
                pub.scheduled_at = now
                job = await queues.enqueue(ctx["redis"], "publish", pub.id, account=pub.account_id,
                                           _job_id=publication_job_id(pub))  # fmt: skip
            enqueued += job is not None
        await db.commit()

        # Auto-leave (ADR-021) for chats whose strikes came earlier: the same job id as the one queued by a failed send,
        # so a chat is never left twice; the job checks the setting and Telegram's rights again.
        for account_id, chat_id in await due_auto_leaves(db):
            await queues.enqueue(ctx["redis"], "leave_chat", account_id, chat_id, "auto_rights", account=account_id,
                                 _job_id=f"leave:{account_id}:{chat_id}")  # fmt: skip

        await direct_planner.plan_direct(db, now)  # private messages: the next people to the free accounts (ADR-044)
        await db.commit()
        for rec in await direct_planner.due_recipients(db, now, ENQUEUE_AHEAD):
            job_id = f"direct:{rec.id}:{rec.attempts}"
            await queues.enqueue(ctx["redis"], "direct_send", rec.id, account=rec.account_id, _job_id=job_id)

        for item in await due_join_items(db, now, ENQUEUE_BATCH):
            job = await queues.enqueue(ctx["redis"], "join", item.id, account=item.account_id,
                                       _job_id=join_job_id(item))  # fmt: skip
            if job is None and item.updated_at < now - REENQUEUE_AFTER:
                item.scheduled_at = now
                job = await queues.enqueue(ctx["redis"], "join", item.id, account=item.account_id,
                                           _job_id=join_job_id(item))  # fmt: skip
            joins += job is not None
        await db.commit()

        for item in await profiles.due_items(db, now, ENQUEUE_BATCH):  # bulk profile changes, paced per account
            await queues.enqueue(
                ctx["redis"],
                "profile_apply",
                item.id,
                account=item.account_id,
                _job_id=f"profile:{item.id}:{item.attempts}:{int(item.scheduled_at.timestamp())}",
            )

        window = int(now.timestamp() // 600)  # at most one AI generation per campaign per 10 minutes
        for campaign_id in await ai_campaign.campaigns_to_fill(db):
            job_id = f"campaign_ai:{campaign_id}:{window}"
            await queues.enqueue(ctx["redis"], "campaign_ai_posts", campaign_id, account=None, _job_id=job_id)

        for item_id in await account_imports.stale_pending_ids(db, now):  # imports the API could not queue
            job_id = f"account_import:{item_id}"
            await queues.enqueue(ctx["redis"], "account_import", item_id, account=None, _job_id=job_id)

        for account_id in await due_chat_syncs(db, now):  # periodic re-sync of chats and folders (12-24 h)
            await queues.enqueue(ctx["redis"], "sync_chats", account_id, account=account_id,
                                 _job_id=f"sync_chats:{account_id}:{now:%Y%m%d%H}")  # fmt: skip

        for collection in await discovery_service.collections_due(db, now):  # joined -> folders -> shared (ADR-042)
            window = int(now.timestamp() // 600)
            await queues.enqueue(
                ctx["redis"],
                "collection_step",
                collection.id,
                account=collection.lead_account_id,
                _job_id=f"collection:{collection.id}:{collection.status.value}:{window}",
            )

        for account_id in await backup.due_failovers(db):  # a dead main session, a backup ready (ADR-043)
            job_id = f"failover:{account_id}:{int(now.timestamp() // 600)}"
            await queues.enqueue(ctx["redis"], "session_failover", account_id, account=account_id, _job_id=job_id)
        for account_id in await backup.due_checks(db, now):  # a backup nobody looked at for a day
            job_id = f"backup_check:{account_id}:{now:%Y%m%d}"
            await queues.enqueue(ctx["redis"], "backup_session_check", account_id, account=account_id, _job_id=job_id)
        for account_id in await backup.due_creations(db, now):  # every account keeps a backup (ADR-055)
            job_id = f"backup_create:{account_id}:{now:%Y%m%d%H}"
            await queues.enqueue(ctx["redis"], "backup_session_create", account_id, account=account_id, _job_id=job_id)

        await _owner_tasks_tick(ctx, db, now)

        if not paused:  # maintenance stops answering too (ADR-027)
            await _auto_reply_tick(ctx, db, now)
        due_members = [] if paused else await interaction_scheduler.due_members(db, now)
        member_accounts = await interaction_scheduler.member_accounts(db, due_members)
        await db.commit()  # leases are saved before the jobs can start
        for member_id in due_members:
            job_id = f"interaction:{member_id}:{int(now.timestamp())}"
            job = await queues.enqueue(ctx["redis"], "interaction_step", member_id,
                                       account=member_accounts.get(member_id), _job_id=job_id)  # fmt: skip
            interactions += job is not None
    return {"planned": planned, "enqueued": enqueued, "joins": joins, "interactions": interactions}


async def _owner_tasks_tick(ctx: dict[str, Any], db: Any, now: datetime) -> None:
    """Global owner tasks (ADR-036): open due runs, have AI texts written, queue items at their exact time.
    Maintenance mode does not stop them: the owner has "Stop all" for that."""
    for task in await owner_tasks.due_tasks(db, now):
        await owner_tasks.start_run(db, task, now)
    await db.commit()
    window = int(now.timestamp() // 600)  # a lost preparation job is queued again after 10 minutes
    for run_id in await owner_tasks.preparing_runs(db):
        await queues.enqueue(ctx["redis"], "owner_task_prepare", run_id, account=None,
                             _job_id=f"owner_prepare:{run_id}:{window}")  # fmt: skip
    await _enqueue_owner_items(ctx, db, await owner_tasks.due_items(db, now, ENQUEUE_AHEAD, ENQUEUE_BATCH), now)
    await db.commit()


async def _enqueue_owner_items(ctx: dict[str, Any], db: Any, items: list[OwnerTaskItem], now: datetime) -> None:
    """Queue items to start exactly at their time (the job id makes a second queueing a no-op)."""
    owner_tasks.keep_gaps(items, now)
    for item in items:
        when = max(item.scheduled_at or now, now)
        job = await queues.enqueue(ctx["redis"], "owner_task_item", item.id, account=item.account_id,
                                   _job_id=owner_tasks.item_job_id(item), _defer_until=when)  # fmt: skip
        if job is None and item.updated_at < now - REENQUEUE_AFTER:  # the job ended without changing the row
            item.scheduled_at = now
            await queues.enqueue(ctx["redis"], "owner_task_item", item.id, account=item.account_id,
                                 _job_id=owner_tasks.item_job_id(item))  # fmt: skip


async def mark_dead(account_id: int, exc: BaseException) -> None:
    """The pool could not connect: Telegram no longer accepts the session. The account shows `dead` in the panel."""
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        if account is None or account.status == AccountStatus.DEAD:
            return
        reason = type(exc).__name__
        account_event(db, account.id, AccountEventType.STATUS_CHANGED, old=account.status, new="dead", reason=reason)
        account.status, account.last_error = AccountStatus.DEAD, reason
        await db.commit()
    log.warning("Account %s: session refused by Telegram (%s), marked dead", account_id, reason)


async def mark_unreachable(account_id: int, exc: BaseException | None) -> None:
    """No connection to Telegram (its proxy or the network): the account shows NO_CONNECTION in the panel and in its
    problems instead of failing silently. `exc` None: a connection works again, the mark goes."""
    async with SessionFactory() as db:
        account = await db.get(TgAccount, account_id)
        if account is None or account.status in (AccountStatus.DEAD, AccountStatus.DISCONNECTED):
            return
        if exc is None:
            if account.last_error == NO_CONNECTION:
                account.last_error = None
                await db.commit()
            return
        if account.last_error in (NO_CONNECTION, ADMIN_DISABLED, ADMIN_PAUSE):
            return  # already marked (one event per outage), or an admin's mark that must stay
        account_event(db, account.id, AccountEventType.ERROR, code=NO_CONNECTION, proxy=account.proxy_enc is not None,
                      reason=f"{type(exc).__name__}: {exc}"[:200])  # fmt: skip
        account.last_error = NO_CONNECTION
        await db.commit()


async def startup(ctx: dict[str, Any]) -> None:
    logging.basicConfig(level=get_settings().log_level)
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    if queues.shards() > 1:  # the admin area shows which process holds an account (ADR-068)
        worker_id += f":w{queues.this_shard()}"
    # Idle activity runs only for sends with activity options (campaigns with idle_activity, ADR-018).
    redis = ctx["redis"]

    async def report_spam(account_id: int, trigger: str, delay: int) -> None:
        await enqueue_spam_check(redis, account_id, trigger, delay)

    limiter = ReactionLimiter(redis)
    runner = ActivityRunner(limiter=limiter, switch=ActivitySwitch(redis), spam_reporter=report_spam)
    ctx["activity_runner"], ctx["reaction_limiter"] = runner, limiter
    ctx["ai_semaphore"] = asyncio.Semaphore(get_settings().interaction_ai_concurrency)
    ctx["spam_reporter"] = lambda account_id, trigger: enqueue_spam_check(redis, account_id, trigger)

    async def report_frozen(account_id: int, exc: BaseException, request: str) -> None:
        await mark_frozen(account_id, type(exc).__name__, request, redis)

    ctx["pool"] = ClientPool(
        ctx["redis"],
        worker_id,
        idle_hook=runner,
        dead_hook=mark_dead,
        unreachable_hook=mark_unreachable,
        frozen_hook=report_frozen,
    )
    ctx["pool"].start()
    log.info("Telegram worker %s started (process %s of %s)", worker_id, queues.this_shard() + 1, queues.shards())


async def shutdown(ctx: dict[str, Any]) -> None:
    if "pool" in ctx:  # a stop during the start comes before the pool exists
        await ctx["pool"].close()


class WorkerSettings:
    # A big account (hundreds of chats) needs more than the default job timeout to sync.
    functions = [
        publish,
        direct_send,
        account_photos_clear,
        func(account_privacy_job, name="account_privacy"),
        premium_quote,
        premium_pay,
        premium_check,
        premium_stop_renewal,
        join,
        join_preview,
        saved_list,
        account_access,
        func(saved_import, timeout=900),
        func(sync_chats, timeout=1800),
        spam_check,
        freeze_check,
        interaction_step,
        leave_chat,
        leave_folder,
        backup_session_create,
        backup_session_check,
        session_failover,
        backup_session_drop,
        func(discovery_search, timeout=1800),
        collection_step,
        campaign_ai_posts,
        profile_apply,
        account_import,
        account_refresh,
        problems_scan,
        health_snapshot,
        folder_link,
        folder_share_owner,
        folder_share_pull,
        health_train,
        billing_expiry,
        billing_sync,
        ai_chats_cleanup,
        func(owner_task_prepare, timeout=1800),
        func(catalog_check, timeout=1800),
        owner_task_item,
        auto_reply_scan,
        chat_activity_check,
        func(chat_activity_account, timeout=1800),
    ]
    # Process 0 runs the schedule and the jobs of no account; the others only the jobs of their accounts (ADR-068).
    cron_jobs = [
        cron(tick, second=set(range(0, 60, TICK_SECONDS)), unique=True, run_at_startup=True),
        cron(problems_scan, minute=set(range(0, 60, 5)), second=0, unique=True, run_at_startup=True),
        cron(health_snapshot, hour=set(range(0, 24, 3)), minute=40, second=0, unique=True, run_at_startup=True),
        cron(
            health_train, weekday=TRAIN_WEEKDAY, hour=TRAIN_AT.hour, minute=TRAIN_AT.minute, second=0, unique=True
        ),  # Monday, before the 06:40 snapshot
        cron(billing_sync, second=15, unique=True),
        cron(ai_chats_cleanup, hour=3, minute=20, second=0, unique=True),
        cron(billing_expiry, minute=set(range(0, 60, 5)), second=30, unique=True, run_at_startup=True),
    ] if queues.this_shard() == 0 else []  # fmt: skip
    queue_name = queues.queue_name(queues.this_shard())
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 100  # concurrent jobs per process; per-account serialisation is done by the pool
    job_timeout = 300
    max_tries = 5
    # On a stop (a deploy) the jobs in progress get this long to finish, so a send in flight gets its answer recorded;
    # what is left is cancelled and runs again after the restart (a cut-off send looks in the chat first, ADR-067).
    # The container's stop_grace_period (deploy/docker-compose.prod.yml) must be longer.
    job_completion_wait = 20
