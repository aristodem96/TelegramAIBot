"""Developer CLI for phase 1 (before the web panel exists).

Usage (from backend/):
    uv run python -m app.cli user create --email you@example.com --role owner
    uv run python -m app.cli account import path/to/name.session --user 1
    uv run python -m app.cli account login +380XXXXXXXXX --user 1
    uv run python -m app.cli account list
    uv run python -m app.cli account refresh 1
    uv run python -m app.cli account sync 1
    uv run python -m app.cli account spamcheck 1
    uv run python -m app.cli account limits 1 2 3 4 5 --interval 120 --messages 20 150 --comments 10 80
    uv run python -m app.cli profile new --user 1 --accounts 1 2 --first "Support {brand}" --bio "..." --var brand=Acme
    uv run python -m app.cli profile ai 1 --user 1 --describe "managers of a coffee shop, friendly" [--usernames]
    uv run python -m app.cli profile avatars 1 --user 1 --media 5 6
    uv run python -m app.cli profile set 1 --user 1 --item 3 --field bio --value "..."
    uv run python -m app.cli profile show|apply|rollback 1 --user 1 [--now]
    uv run python -m app.cli chats list 1
    uv run python -m app.cli post create --user 1 --file post.html
    uv run python -m app.cli post check 1 --account 1 --chat 5
    uv run python -m app.cli post send 1 --account 1 --chat 5
    uv run python -m app.cli ai generate --user 1 --task "..." --variants 3 [--media] [--save]
    uv run python -m app.cli ai usage --user 1
    uv run python -m app.cli join check 1 https://t.me/addlist/xxxx
    uv run python -m app.cli join start --user 1 --accounts 1 2 --links https://t.me/+xxxx @group
    uv run python -m app.cli join status 1
    uv run python -m app.cli activity run 1 --seconds 40 --scope channels
    uv run python -m app.cli campaign activity 1 --on --pause 30 40 --scope both --reaction-chance 15
    uv run python -m app.cli campaign ai 1 --template 1 --mode approval --buffer 2 [--generate]
    uv run python -m app.cli campaign review 1            # AI posts waiting for approval
    uv run python -m app.cli post approve 12 13 --user 1  # / post reject ...
    uv run python -m app.cli interaction group create --user 1 --accounts 1 2 --name test
    uv run python -m app.cli interaction persona 1 [--regenerate --hint "..."]
    uv run python -m app.cli interaction talk 1 --from 1 --to 2 --turns 4
    uv run python -m app.cli interaction group start|pause|stop|status 1
    uv run python -m app.cli interaction group set 1 --intensity high --hours 9 23 --tz Europe/Kyiv
"""

import argparse
import asyncio
import getpass
import json
import random
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.session import SessionFactory
from app.models import (
    AccountChat,
    AccountFolder,
    Campaign,
    Chat,
    InteractionGroup,
    InteractionPair,
    JoinItem,
    JoinTask,
    MediaFile,
    Post,
    ProfileBatch,
    TgAccount,
    User,
)
from app.models.enums import (
    ActivityScope,
    CampaignAiMode,
    ChatType,
    InteractionIntensity,
    PostSource,
    ProfileItemStatus,
    UserRole,
)
from app.services.ai import profiles as ai_profiles
from app.services.ai.emoji import user_premium_emoji
from app.services.ai.generator import EDIT_ACTIONS, AiError, edit_post, generate_posts, record_usage, tokens_used
from app.services.ai.templates import (
    create_template,
    delete_template,
    generate_from_template,
    get_template,
    list_templates,
)
from app.services.billing.subscription import BillingError, get_entitlement, grant_plan, grant_trial
from app.services.interaction import scheduler as interaction_scheduler
from app.services.interaction import service as interaction
from app.services.media.storage import post_media_item, save_media
from app.services.posting import ai_campaign
from app.services.posting import limits as sending_limits
from app.services.posting.exclusions import exclude_chats, exclusion_suggestions, include_chats
from app.services.posting.formatting import FormatError, has_custom_emoji, parse_html, to_html
from app.services.posting.planner import send_pause_range
from app.services.posting.validator import ValidationResult, preflight, validate_post
from app.services.settings import account_limits as settings_account_limits
from app.services.telegram import accounts as acc
from app.services.telegram import profiles
from app.services.telegram.activity import ActivityOptions, ActivityRunner, ActivitySwitch
from app.services.telegram.chats import sync_account_chats
from app.services.telegram.client import ProxyConfig, client_for_account
from app.services.telegram.join_links import LinkError, parse_link
from app.services.telegram.joiner import (
    JoinTaskError,
    cancel_join_task,
    classify_join_error,
    create_join_task,
    preview_link,
)
from app.services.telegram.leave import leave_chat
from app.services.telegram.login_store import LoginStore
from app.services.telegram.pool import AccountBusy, ClientPool
from app.services.telegram.publisher import create_and_publish
from app.services.telegram.reactions import ReactionLimiter
from app.services.telegram.saved_import import import_saved_message, list_saved
from app.services.telegram.spam import apply_spam_check, ask_spambot, release_waiting


def _proxy_from_args(args: argparse.Namespace) -> ProxyConfig | None:
    if not args.proxy:
        return None
    # format: type://[user:pass@]host:port  or  mtproto://secret@host:port
    scheme, rest = args.proxy.split("://", 1)
    creds, _, hostport = rest.rpartition("@")
    host, port = hostport.rsplit(":", 1)
    if scheme == "mtproto":
        return ProxyConfig(type="mtproto", host=host, port=int(port), secret=creds)
    user, _, password = creds.partition(":")
    return ProxyConfig(type=scheme, host=host, port=int(port), username=user or None, password=password or None)


def _print_account(a: TgAccount) -> None:
    premium = "⭐" if a.is_premium else "  "
    print(f"#{a.id:<4} {premium} {a.status.value:<12} @{a.username or '-':<20} {a.phone or '-':<15} user={a.user_id}")


async def user_create(args: argparse.Namespace) -> None:
    password = getpass.getpass("Password: ")
    async with SessionFactory() as db:
        user = User(
            email=args.email,
            password_hash=hash_password(password),
            role=UserRole(args.role),
            email_verified_at=datetime.now(UTC),  # created by the owner: nothing to confirm (ADR-053)
        )
        db.add(user)
        await db.flush()
        await grant_trial(db, user.id)
        await db.commit()
        print(f"Created user #{user.id} {user.email} ({user.role})")


async def account_import(args: argparse.Namespace) -> None:
    path = Path(args.path)
    data = path.read_bytes()
    json_path = Path(args.json) if args.json else path.with_suffix(".json")
    json_data = json_path.read_bytes() if json_path.exists() else None
    print(f"Importing {path.name}" + (f" with {json_path.name}" if json_data else " without .json (service defaults)"))
    async with SessionFactory() as db:
        account = await acc.connect_session_file(
            db, args.user, data, args.api_id, args.api_hash, _proxy_from_args(args), json_data
        )
        _print_account(account)


async def account_login(args: argparse.Namespace) -> None:
    store = LoginStore(Redis.from_url(get_settings().redis_url))
    login_id = await acc.start_login(store, args.user, args.phone, args.api_id, args.api_hash, _proxy_from_args(args))
    code = input("Code from Telegram: ").strip()
    async with SessionFactory() as db:
        try:
            account = await acc.complete_login(db, store, login_id, code=code)
        except acc.PasswordRequired:
            account = await acc.complete_login(db, store, login_id, password=getpass.getpass("2FA password: "))
        _print_account(account)


async def account_list(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        for a in await db.scalars(select(TgAccount).order_by(TgAccount.id)):
            _print_account(a)


async def account_refresh(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        account = await db.get(TgAccount, args.id)
        if account is None:
            sys.exit(f"Account #{args.id} not found")
        _print_account(await acc.refresh_account(db, account))


async def account_sync(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        account = await db.get(TgAccount, args.id)
        if account is None:
            sys.exit(f"Account #{args.id} not found")
        result = await sync_account_chats(db, account)
        print(f"Groups: {len(result.groups)}  added: {result.added}  updated: {result.updated}  left: {result.left}")


async def chats_list(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        query = (
            select(AccountChat, Chat)
            .join(Chat, Chat.id == AccountChat.chat_id)
            .where(AccountChat.account_id == args.account_id)
            .order_by(Chat.title)
        )
        if args.folder:
            folders = list(await db.scalars(select(AccountFolder).where(AccountFolder.account_id == args.account_id)))
            folder = next((f for f in folders if str(f.tg_filter_id) == args.folder or f.title == args.folder), None)
            if folder is None:
                sys.exit("Folder not found (see `account folders`)")
            query = query.where(Chat.id.in_(folder.chat_ids))
        rows = await db.execute(query)
        for link, chat in rows:
            r = link.rights or {}
            flags = "".join(
                [
                    "A" if link.is_admin else "-",
                    "T" if r.get("send_text") else "-",
                    "M" if r.get("send_media") else "-",
                    "L" if r.get("embed_links") else "-",
                ]
            )
            state = "excluded" if link.is_excluded else ("member" if link.is_member else "left")
            slow = f"slow={chat.slowmode_seconds}s" if chat.slowmode_seconds else ""
            kind = {"channel": "channel", "supergroup": "group", "group": "group"}[chat.type.value]
            if chat.type == ChatType.CHANNEL and not chat.linked_chat_id:
                kind = "readonly"  # channel without comments: idle-time activity only
            title = chat.title[:34]
            print(f"{chat.id:<5} {kind:<8} {flags} {state:<9} {title:<34} {chat.members_count or '-':>7} {slow}")
        print("flags: A=admin T=text M=media L=links")


def _print_issues(title: str, result: ValidationResult) -> None:
    print(f"{title}: {'OK' if result.ok else 'ERRORS'}")
    for i in result.issues:
        print(f"  [{i.level}] {i.code}: {i.message} {i.params or ''}")


async def media_add(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        for path in args.paths:
            media = await save_media(db, args.user, Path(path).name, Path(path).read_bytes(), args.as_document)
            print(f"media #{media.id}: {media.kind} {media.filename} {media.size} bytes")
        await db.commit()


async def post_create(args: argparse.Namespace) -> None:
    source = Path(args.file).read_text() if args.file else (args.html or "")
    try:
        parsed = parse_html(source)
    except FormatError as exc:
        sys.exit("Format errors:\n  " + "\n  ".join(exc.errors))
    media: list[dict] = []
    if args.media:
        async with SessionFactory() as db:
            for media_id in args.media:
                m = await db.get(MediaFile, media_id)
                if m is None or m.user_id != args.user:
                    sys.exit(f"Media #{media_id} not found")
                media.append(post_media_item(m))
    _print_issues("Regular account", validate_post(parsed.text, parsed.entities, media, is_premium=False,
                                                   premium_fallback=args.premium_fallback))  # fmt: skip
    _print_issues("Premium account", validate_post(parsed.text, parsed.entities, media, is_premium=True))
    async with SessionFactory() as db:
        post = Post(
            user_id=args.user,
            title=args.title,
            text=parsed.text,
            entities=parsed.entities,
            media=media,
            has_premium_content=has_custom_emoji(parsed.entities),
            premium_fallback=args.premium_fallback,
        )
        db.add(post)
        await db.commit()
        print(f"Created post #{post.id}")


async def post_check(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        post, account, chat = (
            await db.get(Post, args.id),
            await db.get(TgAccount, args.account),
            await db.get(Chat, args.chat),
        )
        if not (post and account and chat):
            sys.exit("Post, account or chat not found")
        link = await db.scalar(
            select(AccountChat).where(AccountChat.account_id == account.id, AccountChat.chat_id == chat.id)
        )
        if link is None:
            sys.exit("Account is not linked to this chat (run account sync)")
        content = validate_post(post.text, post.entities, post.media, is_premium=account.is_premium,
                                premium_fallback=post.premium_fallback)  # fmt: skip
        _print_issues("Content", content)
        _print_issues("Preflight", preflight(account, link, chat, post.text, content.entities, post.media))


async def post_send(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        post = await db.get(Post, args.id)
        if post is None:
            sys.exit("Post not found")
        pub, outcome = await create_and_publish(db, post.user_id, args.account, args.chat, post.id)
        print(f"Publication #{pub.id}: {outcome.status.value} {outcome.code or ''} {outcome.message or ''}")
        if outcome.retry_at:
            print(f"Retry at {outcome.retry_at:%Y-%m-%d %H:%M:%S} UTC")


async def interaction_group_create(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        group = await interaction.create_group(
            db, args.user, args.name, args.accounts, intensity=InteractionIntensity(args.intensity),
            language=args.language,
        )  # fmt: skip
        await db.commit()
        print(f"Interaction group #{group.id} {group.name!r}: {len(group.members)} accounts, status={group.status}, "
              f"language={group.language or 'each account its own'}")  # fmt: skip


async def interaction_group_control(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        group = await db.get(InteractionGroup, args.group)
        if group is None:
            sys.exit("Group not found")
        if args.command == "start":
            await interaction_scheduler.start_group(db, group)
        elif args.command == "pause":
            await interaction_scheduler.pause_group(db, group)
        elif args.command == "stop":
            closed = await interaction_scheduler.stop_group(db, group)
            print(f"closed dialogs: {closed}")
        await db.commit()
        await _print_group(db, group)


async def interaction_group_set(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        group = await db.get(InteractionGroup, args.group)
        if group is None:
            sys.exit("Group not found")
        if args.intensity:
            group.intensity = InteractionIntensity(args.intensity)
        if args.hours:
            group.active_from_hour, group.active_to_hour = args.hours
        if args.tz:
            group.timezone = args.tz
        await db.commit()
        await _print_group(db, group)


async def _print_group(db: AsyncSession, group: InteractionGroup) -> None:
    now = datetime.now(UTC)
    working = interaction_scheduler.in_working_hours(group, now)
    print(f"Group #{group.id} {group.name!r}: {group.status}, intensity={group.intensity}, "
          f"hours={group.active_from_hour}-{group.active_to_hour} {group.timezone}, "
          f"language={group.language or 'own'}, working now={working}")  # fmt: skip
    for m in group.members:
        sent = await interaction_scheduler.sent_since(db, m.account_id, now - timedelta(days=1))
        when = f"in {int((m.next_action_at - now).total_seconds())} s" if m.next_action_at else "-"
        print(f"  account #{m.account_id}: {m.status} next={when} sent_24h={sent} {m.left_reason or ''}")
    pairs = await db.scalars(select(InteractionPair).where(InteractionPair.group_id == group.id)
                             .order_by(InteractionPair.id.desc()).limit(5))  # fmt: skip
    for p in pairs:
        who = f"#{p.account_a_id}<->#{p.account_b_id}"
        print(f"  dialog #{p.id} {who} {p.status} '{p.topic}' messages={p.messages_count}")


async def interaction_group_language(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        group = await db.get(InteractionGroup, args.group)
        if group is None:
            sys.exit("Group not found")
        await interaction.set_group_language(db, group, args.language)
        await db.commit()
        print(f"Group #{group.id}: language={group.language or 'each account its own'}")


async def interaction_persona(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        account = await db.get(TgAccount, args.account)
        if account is None:
            sys.exit("Account not found")
        persona = await interaction.ensure_persona(db, account, regenerate=args.regenerate, hint=args.hint)
        await db.commit()
    print(json.dumps(persona, ensure_ascii=False, indent=2))


async def interaction_talk(args: argparse.Namespace) -> None:
    """Live check: two accounts of a group exchange `turns` AI messages in private chat (real delays)."""
    async with SessionFactory() as db:
        group = await db.get(InteractionGroup, args.group)
        a, b = await db.get(TgAccount, args.sender), await db.get(TgAccount, args.receiver)
        if group is None or a is None or b is None:
            sys.exit("Group or account not found")
        members = {m.account_id for m in group.members}
        if not {a.id, b.id} <= members:
            sys.exit("Both accounts must be members of the group")
        clients = {acc.id: client_for_account(acc) for acc in (a, b)}
        redis = Redis.from_url(get_settings().redis_url)
        limiter = ReactionLimiter(redis)
        for c in clients.values():
            await c.connect()
        try:
            sender, receiver = a, b
            for turn in range(1, args.turns + 1):
                if turn > 1:
                    pause = random.uniform(5, 15)  # the partner "notices" the message
                    print(f"   ... {pause:.0f} s")
                    await asyncio.sleep(pause)
                client = clients[sender.id]
                result = await interaction.dialog_step(
                    db, group.id, sender, receiver, client, limiter=limiter, reaction_chance=args.reaction_chance
                )
                mark = " (+reaction)" if result.reacted else ""
                print(f"{turn}. #{sender.id} -> #{receiver.id} [{result.status}]{mark} {result.text or result.code}")
                if result.status != "sent":
                    break
                sender, receiver = receiver, sender
        finally:
            for c in clients.values():
                await c.disconnect()
            await redis.aclose()


async def account_folders(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        account = await db.get(TgAccount, args.id)
        if account is None:
            sys.exit("Account not found")
        folders = await db.scalars(
            select(AccountFolder).where(AccountFolder.account_id == account.id).order_by(AccountFolder.tg_filter_id)
        )
        print(f"account #{account.id}: chats synced at {account.chats_synced_at or 'never'}")
        for f in folders:
            kind = "shared (addlist)" if f.is_chatlist else "folder"
            print(f"  {f.tg_filter_id:<4} {f.emoticon or ' '} {f.title!r:<30} {kind:<16} chats={len(f.chat_ids)}")


async def account_limits(args: argparse.Namespace) -> None:
    """Own sending interval and limits of accounts (bulk). -1 = back to the default; 0 = no limit."""

    def value(v: int) -> int | None:
        return None if v < 0 else v

    async with SessionFactory() as db:
        accounts = list(await db.scalars(select(TgAccount).where(TgAccount.id.in_(args.ids)).order_by(TgAccount.id)))
        if len(accounts) != len(set(args.ids)):
            sys.exit("Some accounts not found")
        for a in accounts:
            if args.interval is not None:
                a.send_interval_seconds = value(args.interval)
            if args.messages:
                a.max_messages_per_hour, a.max_messages_per_day = map(value, args.messages)
            if args.comments:
                a.max_comments_per_hour, a.max_comments_per_day = map(value, args.comments)
        await db.commit()
        defaults = await settings_account_limits(db)
        for a in accounts:
            m, c = (
                sending_limits.limits_for(a, sending_limits.MESSAGE, defaults),
                sending_limits.limits_for(a, sending_limits.COMMENT, defaults),
            )
            interval = f"{a.send_interval_seconds} s" if a.send_interval_seconds else "campaign pause"
            print(f"#{a.id}: interval={interval}  messages {m.per_hour}/h {m.per_day}/day  "
                  f"comments {c.per_hour}/h {c.per_day}/day  (0 = no limit)")  # fmt: skip


def _print_batch(batch: ProfileBatch, accounts: dict[int, TgAccount]) -> None:
    reverts = f" (rollback of #{batch.reverts_batch_id})" if batch.reverts_batch_id else ""
    print(f"profile batch #{batch.id}: {batch.status}{reverts}")
    for item in batch.items:
        account = accounts.get(item.account_id)
        old = f"{account.first_name or ''} @{account.username or '-'}" if account else ""
        new = {f: getattr(item, f) for f in profiles.FIELDS if getattr(item, f) is not None}
        avatar = f" avatar=media#{item.avatar_media_id}" if item.avatar_media_id else ""
        issues = profiles.problems(item, account) if account else []
        notes = ("  ERR: " + "; ".join(issues) if issues else "") + (f"  {item.error_code}" if item.error_code else "")
        print(f"  item #{item.id} account #{item.account_id} [{old}] {item.status} -> {new}{avatar}{notes}")


async def _batch_accounts(db: AsyncSession, batch: ProfileBatch) -> dict[int, TgAccount]:
    ids = [i.account_id for i in batch.items]
    return {a.id: a for a in await db.scalars(select(TgAccount).where(TgAccount.id.in_(ids)))}


async def _apply_now(db: AsyncSession, batch: ProfileBatch) -> None:
    """CLI only (no worker): apply pending items one by one with the configured pause."""
    pause = get_settings().profile_change_interval
    for n, item in enumerate([i for i in batch.items if i.status == ProfileItemStatus.PENDING]):
        if n:
            print(f"   ... {pause:.0f} s")
            await asyncio.sleep(pause)
        account = await db.get(TgAccount, item.account_id)
        client = client_for_account(account)
        await client.connect()
        try:
            print(f"item #{item.id}: {await profiles.apply_item(db, item.id, client)}")
        finally:
            await client.disconnect()


async def profile_cmd(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        if args.command == "new":
            templates = {f: v for f, v in (("first_name", args.first), ("last_name", args.last), ("bio", args.bio),
                                           ("username", args.username)) if v is not None}  # fmt: skip
            variables = dict(v.split("=", 1) for v in args.var or [])
            batch = await profiles.create_batch(db, args.user, args.accounts, templates=templates, variables=variables,
                                                note=args.note)  # fmt: skip
        else:
            batch = await profiles.get_batch(db, args.user, args.batch)
        if args.command == "ai":
            await ai_profiles.ai_fill(db, batch, args.describe, language=args.language, with_username=args.usernames)
        elif args.command == "avatars":
            await profiles.assign_avatars(db, batch, args.media)
        elif args.command == "set":
            await profiles.set_value(db, batch, args.item, args.field, None if args.value == "-" else args.value)
        elif args.command == "apply":
            await profiles.start_batch(db, batch)
        elif args.command == "rollback":
            batch = await profiles.rollback_batch(db, batch)
        await db.commit()
        if args.command in ("apply", "rollback") and args.now:
            await _apply_now(db, batch)
            await db.refresh(batch)
        _print_batch(batch, await _batch_accounts(db, batch))


async def account_spamcheck(args: argparse.Namespace) -> None:
    """Ask @SpamBot about the account now and apply the answer (pause / release)."""
    async with SessionFactory() as db:
        account = await db.get(TgAccount, args.id)
        if account is None:
            sys.exit("Account not found")
        client = client_for_account(account)
        await client.connect()
        try:
            check = await ask_spambot(client)
        finally:
            await client.disconnect()
        if apply_spam_check(db, account, check, "manual"):
            await release_waiting(db, account.id)
        await db.commit()
        until = check.until.isoformat() if check.until else "-"
        print(f"{check.status.value} until={until} account={account.status.value} paused_until={account.paused_until}")
        print(check.text)


async def activity_run(args: argparse.Namespace) -> None:
    """One idle-activity session of an account (manual check on a live account, real delays)."""
    async with SessionFactory() as db:
        account = await db.get(TgAccount, args.account)
    if account is None:
        sys.exit("Account not found")
    options = ActivityOptions(
        scope=ActivityScope(args.scope), chat_ids=frozenset(args.chats or ()), reaction_chance=args.reaction_chance
    )
    redis = Redis.from_url(get_settings().redis_url)
    client = client_for_account(account)
    await client.connect()
    try:
        switch = ActivitySwitch(redis)
        if await switch.is_off(account.id):
            ttl = await redis.ttl(f"tg:activity_off:{account.id}")
            sys.exit(f"Activity of the account is off for {ttl} s more (FloodWait / PeerFlood earlier)")
        limiter = ReactionLimiter(redis) if args.reaction_chance else None
        stats = await ActivityRunner(limiter=limiter, switch=switch)(client, account, args.seconds, options)
    finally:
        await client.disconnect()
        await redis.aclose()
    print(f"chats={stats.chats} read={stats.read} views={stats.views} reactions={stats.reactions} "
          f"seconds={stats.seconds} stopped_by={stats.stopped_by or '-'} chat_ids={stats.chat_ids}")  # fmt: skip


async def campaign_activity(args: argparse.Namespace) -> None:
    """Idle activity settings of a campaign (until the web panel exists)."""
    async with SessionFactory() as db:
        campaign = await db.get(Campaign, args.id)
        if campaign is None:
            sys.exit("Campaign not found")
        if args.on or args.off:
            campaign.idle_activity = bool(args.on)
        if args.pause:
            campaign.pause_min_seconds, campaign.pause_max_seconds = sorted(args.pause)
        if args.scope:
            campaign.activity_scope = ActivityScope(args.scope)
        if args.reaction_chance is not None:
            campaign.activity_reaction_chance = args.reaction_chance
        if args.chats:
            campaign.activity_chat_ids = args.chats
        await db.commit()
        lo, hi = send_pause_range(campaign)
        print(
            f"campaign #{campaign.id}: idle_activity={campaign.idle_activity} pause={lo:g}-{hi:g}s "
            f"scope={campaign.activity_scope} reactions={campaign.activity_reaction_chance}% "
            f"chats={campaign.activity_chat_ids or '-'}"
        )


async def campaign_ai(args: argparse.Namespace) -> None:
    """AI generation in a campaign (ADR-015): template, mode (approval / auto / off), posts prepared ahead."""
    async with SessionFactory() as db:
        campaign = await db.get(Campaign, args.id)
        if campaign is None:
            sys.exit("Campaign not found")
        mode = CampaignAiMode(args.mode) if args.mode else None
        await ai_campaign.configure(db, campaign, template_id=args.template, mode=mode, buffer=args.buffer)
        await db.commit()
        if args.generate:  # also before the campaign is started: prepare and approve posts in advance
            print(f"generated: {await ai_campaign.generate_campaign_posts(db, campaign)}")
        state = await ai_campaign.posts_state(db, campaign.id)
        print(f"campaign #{campaign.id}: ai_mode={campaign.ai_mode} template={campaign.ai_template_id or '-'} "
              f"buffer={campaign.ai_buffer}  ready={state.ready} waiting_approval={state.pending}")  # fmt: skip


async def campaign_review(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        posts = await ai_campaign.pending_posts(db, args.id)
        if not posts:
            print("No AI posts waiting for approval")
        for post in posts:
            print(f"\n===== post #{post.id} =====\n{to_html(post.text, post.entities)}")
        if posts:
            print("\napprove: `post approve <ids> --user N`, reject: `post reject <ids> --user N`")


async def post_review(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        changed = await ai_campaign.review_posts(db, args.user, args.ids, approve=args.command == "approve")
        await db.commit()
        print(f"{'approved' if args.command == 'approve' else 'rejected'}: {changed}")


async def saved_list(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        account = await db.get(TgAccount, args.account)
    if account is None:
        sys.exit("Account not found")
    client = client_for_account(account)
    await client.connect()
    try:
        for item in await list_saved(client, args.limit):
            media = ",".join(item.media) or "-"
            print(f"{item.message_id:<7} {item.date:%Y-%m-%d %H:%M} {media:<16} {item.preview!r}")
    finally:
        await client.disconnect()


async def saved_import(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        account = await db.get(TgAccount, args.account)
        if account is None:
            sys.exit("Account not found")
        client = client_for_account(account)
        await client.connect()
        try:
            post = await import_saved_message(db, client, account.user_id, args.message_id, args.title)
        finally:
            await client.disconnect()
        await db.commit()
        kinds = ",".join(m["type"] for m in post.media) or "no media"
        print(f"Imported post #{post.id}: {len(post.text)} chars, {len(post.entities)} entities, {kinds}")
        _print_issues("Regular account", validate_post(post.text, post.entities, post.media, is_premium=False))
        _print_issues("Premium account", validate_post(post.text, post.entities, post.media, is_premium=True))


def _print_variants(result, *, title: str, user_id: int, db, save: bool, premium_fallback: bool = False):  # type: ignore[no-untyped-def]
    """Print AI variants with their checks; with `save`, store valid ones as new posts. Returns the saved posts."""
    u = result.usage
    print(f"model={result.model} tokens: in={u.input_tokens} out={u.output_tokens} "
          f"cache_read={u.cache_read_tokens} cache_write={u.cache_write_tokens}")  # fmt: skip
    saved = []
    for n, v in enumerate(result.variants, 1):
        print(f"\n===== Variant {n}: {'OK' if v.ok else 'ERRORS'} =====\n{v.html}")
        for err in v.format_errors:
            print(f"  [error] FORMAT: {err}")
        if v.validation is not None:
            for i in v.validation.issues:
                print(f"  [{i.level}] {i.code}: {i.message} {i.params or ''}")
        if save and v.ok:
            premium = has_custom_emoji(v.entities)
            post = Post(user_id=user_id, text=v.text, entities=v.entities, source=PostSource.AI, title=title[:255],
                        has_premium_content=premium, premium_fallback=premium_fallback)  # fmt: skip
            db.add(post)
            saved.append(post)
    return saved


async def ai_generate(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        if await db.get(User, args.user) is None:
            sys.exit(f"User #{args.user} not found")
        if args.template:
            template = await get_template(db, args.user, args.template)
            result = await generate_from_template(db, template, variants=args.variants)
            title = f"AI: {template.name}"
        else:
            task = Path(args.task_file).read_text() if args.task_file else (args.task or "")
            emoji = await user_premium_emoji(db, args.user) if args.premium_emoji else None
            result = await generate_posts(task, variants=args.variants or 3, with_media=args.media, premium_emoji=emoji)
            await record_usage(db, args.user, "generate", result.model, result.usage)
            title = f"AI: {task.strip()[:60]}"
        # Posts with Premium emoji fall back to regular emoji on accounts without Premium.
        saved = _print_variants(result, title=title, user_id=args.user, db=db, save=args.save, premium_fallback=True)
        await db.flush()
        for post in saved:
            print(f"saved as post #{post.id}")
        await db.commit()


async def ai_edit(args: argparse.Namespace) -> None:
    """Rewrite / shorten / expand / translate a saved post; --save stores valid versions as new posts."""
    async with SessionFactory() as db:
        post = await db.get(Post, args.post)
        if post is None:
            sys.exit("Post not found")
        result = await edit_post(to_html(post.text, post.entities), args.action, language=args.language,
                                 instruction=args.instruction, variants=args.variants, with_media=bool(post.media),
                                 premium=post.has_premium_content)  # fmt: skip
        await record_usage(db, post.user_id, "edit", result.model, result.usage)
        title = f"AI {args.action}: {post.title or post.id}"
        saved = _print_variants(result, title=title, user_id=post.user_id, db=db, save=args.save,
                                premium_fallback=post.premium_fallback)  # fmt: skip
        for new in saved:
            new.media = list(post.media)  # the edited text keeps the original media
        await db.flush()
        for new in saved:
            print(f"saved as post #{new.id}")
        await db.commit()


async def ai_template_create(args: argparse.Namespace) -> None:
    task = Path(args.task_file).read_text() if args.task_file else (args.task or "")
    brand = Path(args.brand_file).read_text() if args.brand_file else args.brand
    async with SessionFactory() as db:
        template = await create_template(db, args.user, args.name, task, brand=brand, variants=args.variants,
                                         with_media=args.media, premium_emoji=args.premium_emoji)  # fmt: skip
        await db.commit()
        print(f"template #{template.id} {template.name!r} created")


async def ai_emoji(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        emoji = await user_premium_emoji(db, args.user)
    if not emoji:
        print("No Premium emoji in the user's posts yet (import posts with them from Saved Messages)")
    for doc_id, char in emoji.items():
        print(f"{char}  {doc_id}")


async def ai_template_list(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        for t in await list_templates(db, args.user):
            brand = f", brand {len(t.brand)} chars" if t.brand else ""
            print(f"#{t.id:<4} {t.name!r}: variants={t.variants} media={t.with_media}{brand}\n      {t.task[:100]!r}")


async def ai_template_delete(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        await delete_template(db, args.user, args.id)
        await db.commit()
        print(f"template #{args.id} deleted")


async def ai_usage(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        print(f"User #{args.user}: {await tokens_used(db, args.user)} tokens total")


async def join_check(args: argparse.Namespace) -> None:
    link = parse_link(args.link)
    async with SessionFactory() as db:
        account = await db.get(TgAccount, args.account)
        if account is None:
            sys.exit(f"Account #{args.account} not found")
    # Through the pool: refuses if a worker holds the account (two connections kill the session).
    pool = ClientPool(Redis.from_url(get_settings().redis_url), "cli")
    try:
        async with pool.client(account) as client:
            p = await preview_link(client, link)
    except AccountBusy:
        sys.exit("The account is in use by the worker right now, try again in a minute")
    except Exception as exc:
        info = classify_join_error(exc)
        sys.exit(f"{info.code}: {info.message}. {info.hint}")
    finally:
        await pool.close()
    flags = [f for f, on in (("already a member", p.already), ("join request needed", p.request_needed)) if on]
    print(f"{link.kind.value}: {p.title or '-'}  members={p.members_count or '-'}  {', '.join(flags)}")
    for c in p.chats:
        print(f"  {'✓' if c.is_member else ' '} {c.tg_chat_id:<16} {c.title}")


async def join_start(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        task = await create_join_task(
            db, args.user, args.accounts, args.links, chat_filter=args.chats, interval_seconds=args.interval
        )
        await db.commit()
        last = max(i.scheduled_at for i in task.items)
        print(f"Join task #{task.id}: {len(task.items)} joins, interval {task.interval_seconds}s, "
              f"last planned at {last:%H:%M:%S} UTC. The worker runs it; check `join status {task.id}`.")  # fmt: skip


async def join_status(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        task = await db.get(JoinTask, args.task)
        if task is None:
            sys.exit(f"Join task #{args.task} not found")
        items = await db.scalars(select(JoinItem).where(JoinItem.task_id == task.id).order_by(JoinItem.id))
        print(f"Join task #{task.id}: {task.status.value}")
        for i in items:
            when = i.done_at or i.scheduled_at
            extra = f"+{i.joined_count}" if i.joined_count else ""
            print(f"  acc#{i.account_id:<4} {i.status.value:<9} {extra:<4} {when:%H:%M:%S} {i.link}  {i.title or ''}"
                  f"{'  ' + i.error_code + ': ' + (i.error_text or '') if i.error_code else ''}")  # fmt: skip


async def join_cancel(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        print(f"Cancelled, {await cancel_join_task(db, args.task)} pending joins skipped")


async def chats_exclude(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        account = await db.get(TgAccount, args.account)
        if account is None:
            sys.exit("Account not found")
        pairs = [(account.id, chat_id) for chat_id in args.chats]
        if args.include:
            await include_chats(db, account.user_id, pairs)
        else:
            await exclude_chats(db, account.user_id, pairs, args.reason)
        await db.commit()
        print(f"{'Included' if args.include else 'Excluded'}: {len(pairs)}")


async def chats_problems(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        for s in await exclusion_suggestions(db, args.user, args.threshold):
            hint = "  -> cannot write: `chats leave`" if s.write_forbidden_errors else ""
            print(f"account #{s.account_id}  chat #{s.chat_id} {s.chat_title!r}: "
                  f"{s.consecutive_errors} errors in a row{hint}")  # fmt: skip


async def chats_leave(args: argparse.Namespace) -> None:
    """Leave chats with one account now (the panel's "Leave the group" button, single or bulk)."""
    async with SessionFactory() as db:
        account = await db.get(TgAccount, args.account)
        if account is None:
            sys.exit("Account not found")
        client = client_for_account(account)
        await client.connect()
        try:
            for chat_id in args.chats:
                result = await leave_chat(db, client, account, chat_id, reason=args.reason or "manual",
                                          actor_user_id=account.user_id)  # fmt: skip
                print(f"chat #{chat_id}: {result.status} {result.reason or ''}")
        finally:
            await client.disconnect()


async def user_settings(args: argparse.Namespace) -> None:
    async with SessionFactory() as db:
        user = await db.get(User, args.id)
        if user is None:
            sys.exit("User not found")
        if args.auto_leave:
            user.auto_leave_forbidden_chats = args.auto_leave == "on"
        await db.commit()
        print(f"user #{user.id}: auto_leave_forbidden_chats={user.auto_leave_forbidden_chats}")


async def user_plan(args: argparse.Namespace) -> None:
    """Show the subscription of a user; with --plan and --days give / extend a plan by hand (ADR-026)."""
    async with SessionFactory() as db:
        if await db.get(User, args.id) is None:
            sys.exit("User not found")
        if args.plan:
            try:
                await grant_plan(db, args.id, args.plan, args.days)
            except BillingError as exc:
                sys.exit(str(exc))
            await db.commit()
        ent = await get_entitlement(db, args.id)
        print(f"user #{args.id}: plan={ent.plan.code} state={ent.state.value} active_until={ent.active_until}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(required=True)

    user = sub.add_parser("user").add_subparsers(required=True)
    p = user.add_parser("create")
    p.add_argument("--email", required=True)
    p.add_argument("--role", default="user", choices=[r.value for r in UserRole])
    p.set_defaults(func=user_create)
    p = user.add_parser("settings", help="show / change user settings")
    p.add_argument("id", type=int)
    p.add_argument("--auto-leave", choices=["on", "off"], help="leave chats after repeated 'write forbidden' errors")
    p.set_defaults(func=user_settings)
    p = user.add_parser("plan", help="show the subscription; --plan / --days give or extend a plan by hand")
    p.add_argument("id", type=int)
    p.add_argument("--plan", help="plan code: start / pro / business")
    p.add_argument("--days", type=int, default=30)
    p.set_defaults(func=user_plan)

    account = sub.add_parser("account").add_subparsers(required=True)

    def tg_opts(p: argparse.ArgumentParser) -> None:
        p.add_argument("--user", type=int, required=True, help="owner user id")
        p.add_argument("--api-id", type=int)
        p.add_argument("--api-hash")
        p.add_argument("--proxy", help="socks5://user:pass@host:port | http://host:port | mtproto://secret@host:port")

    p = account.add_parser("import", help="import .session (+ .json next to it, if present)")
    p.add_argument("path")
    p.add_argument("--json", help="path to .json with app_id/app_hash/device (default: <session>.json)")
    tg_opts(p)
    p.set_defaults(func=account_import)

    p = account.add_parser("login")
    p.add_argument("phone")
    tg_opts(p)
    p.set_defaults(func=account_login)

    account.add_parser("list").set_defaults(func=account_list)

    p = account.add_parser("refresh")
    p.add_argument("id", type=int)
    p.set_defaults(func=account_refresh)

    p = account.add_parser("sync", help="sync groups of the account")
    p.add_argument("id", type=int)
    p.set_defaults(func=account_sync)

    p = account.add_parser("folders", help="chat folders of the account (from the last sync)")
    p.add_argument("id", type=int)
    p.set_defaults(func=account_folders)

    p = account.add_parser("limits", help="own send interval and hourly/daily limits of accounts (bulk)")
    p.add_argument("ids", type=int, nargs="+")
    p.add_argument("--interval", type=int, help="seconds between any two sends of the account (-1 = default)")
    p.add_argument("--messages", type=int, nargs=2, metavar=("PER_HOUR", "PER_DAY"), help="messages to groups")
    p.add_argument("--comments", type=int, nargs=2, metavar=("PER_HOUR", "PER_DAY"), help="comments under posts")
    p.set_defaults(func=account_limits)

    p = account.add_parser("spamcheck", help="ask @SpamBot about the account, pause / release it")
    p.add_argument("id", type=int)
    p.set_defaults(func=account_spamcheck)

    post = sub.add_parser("post").add_subparsers(required=True)
    p = post.add_parser("create", help="create a post from Telegram-HTML and validate it")
    p.add_argument("--user", type=int, required=True)
    p.add_argument("--title")
    p.add_argument("--media", type=int, nargs="+", help="media ids from `media add` (2-10 = album)")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--html")
    src.add_argument("--file")
    p.add_argument("--premium-fallback", action="store_true", help="send custom emoji as regular on non-Premium")
    p.set_defaults(func=post_create)

    for command in ("approve", "reject"):
        p = post.add_parser(command, help=f"{command} AI posts generated for a campaign")
        p.add_argument("ids", type=int, nargs="+")
        p.add_argument("--user", type=int, required=True)
        p.set_defaults(func=post_review, command=command)

    for name, func, help_ in (("check", post_check, "dry run: validate + preflight"), ("send", post_send, "send now")):
        p = post.add_parser(name, help=help_)
        p.add_argument("id", type=int)
        p.add_argument("--account", type=int, required=True)
        p.add_argument("--chat", type=int, required=True, help="chat id from `chats list`")
        p.set_defaults(func=func)

    media = sub.add_parser("media").add_subparsers(required=True)
    p = media.add_parser("add", help="upload files to media storage")
    p.add_argument("paths", nargs="+")
    p.add_argument("--user", type=int, required=True)
    p.add_argument("--as-document", action="store_true")
    p.set_defaults(func=media_add)

    saved = sub.add_parser("saved", help="posts from the account's Saved Messages").add_subparsers(required=True)
    p = saved.add_parser("list")
    p.add_argument("account", type=int)
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=saved_list)
    p = saved.add_parser("import")
    p.add_argument("account", type=int)
    p.add_argument("message_id", type=int)
    p.add_argument("--title")
    p.set_defaults(func=saved_import)

    chats = sub.add_parser("chats").add_subparsers(required=True)
    p = chats.add_parser("exclude", help="exclude chats from the account's sending pool (or --include back)")
    p.add_argument("account", type=int)
    p.add_argument("chats", type=int, nargs="+")
    p.add_argument("--reason")
    p.add_argument("--include", action="store_true")
    p.set_defaults(func=chats_exclude)
    p = chats.add_parser("leave", help="leave chats with the account (single or bulk)")
    p.add_argument("account", type=int)
    p.add_argument("chats", type=int, nargs="+", help="chat ids from `chats list`")
    p.add_argument("--reason")
    p.set_defaults(func=chats_leave)
    p = chats.add_parser("problems", help="chats suggested for exclusion (N errors in a row)")
    p.add_argument("--user", type=int, required=True)
    p.add_argument("--threshold", type=int)
    p.set_defaults(func=chats_problems)

    p = chats.add_parser("list")
    p.add_argument("account_id", type=int)
    p.add_argument("--folder", help="only chats of this folder (id or title from `account folders`)")
    p.set_defaults(func=chats_list)

    ai = sub.add_parser("ai", help="AI post generation").add_subparsers(required=True)
    p = ai.add_parser("generate", help="generate post variants for a task or a saved template")
    p.add_argument("--user", type=int, required=True)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--task")
    src.add_argument("--task-file")
    src.add_argument("--template", type=int, help="template id from `ai template list`")
    p.add_argument("--variants", type=int, help="default: 3 or the template's value")
    p.add_argument("--media", action="store_true", help="post will have media: use caption length limit")
    p.add_argument("--save", action="store_true", help="save valid variants as posts")
    p.add_argument("--premium-emoji", action="store_true", help="let the AI use the user's Premium emoji (task mode)")
    p.set_defaults(func=ai_generate)
    p = ai.add_parser("emoji", help="Premium emoji of the user available to the AI (from their posts)")
    p.add_argument("--user", type=int, required=True)
    p.set_defaults(func=ai_emoji)
    p = ai.add_parser("edit", help="rewrite / shorten / expand / translate a saved post")
    p.add_argument("post", type=int)
    p.add_argument("--action", required=True, choices=EDIT_ACTIONS)
    p.add_argument("--language", help="target language for translate, e.g. English / uk")
    p.add_argument("--instruction", help="extra wish, e.g. 'more formal', 'add a question at the end'")
    p.add_argument("--variants", type=int, default=1)
    p.add_argument("--save", action="store_true", help="save valid versions as new posts (media are kept)")
    p.set_defaults(func=ai_edit)
    tpl = ai.add_parser("template", help="saved generation tasks").add_subparsers(required=True)
    p = tpl.add_parser("create")
    p.add_argument("--user", type=int, required=True)
    p.add_argument("--name", required=True)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--task")
    src.add_argument("--task-file")
    p.add_argument("--brand", help="about the brand / product / audience")
    p.add_argument("--brand-file")
    p.add_argument("--variants", type=int, default=3)
    p.add_argument("--media", action="store_true", help="posts will have media: caption length limit")
    p.add_argument("--premium-emoji", action="store_true", help="let the AI use the user's Premium emoji")
    p.set_defaults(func=ai_template_create)
    p = tpl.add_parser("list")
    p.add_argument("--user", type=int, required=True)
    p.set_defaults(func=ai_template_list)
    p = tpl.add_parser("delete")
    p.add_argument("--user", type=int, required=True)
    p.add_argument("id", type=int)
    p.set_defaults(func=ai_template_delete)
    p = ai.add_parser("usage", help="tokens spent by the user")
    p.add_argument("--user", type=int, required=True)
    p.set_defaults(func=ai_usage)

    join = sub.add_parser("join", help="join groups, channels and chat folders").add_subparsers(required=True)
    p = join.add_parser("check", help="preview a link with one account (no joining)")
    p.add_argument("account", type=int)
    p.add_argument("link")
    p.set_defaults(func=join_check)
    p = join.add_parser("start", help="create a join task (executed by the worker)")
    p.add_argument("--user", type=int, required=True)
    p.add_argument("--accounts", type=int, nargs="+", required=True)
    p.add_argument("--links", nargs="+", required=True)
    p.add_argument("--chats", type=int, nargs="+", help="chat folders: join only these tg chat ids")
    p.add_argument("--interval", type=int, help="seconds between joins of one account")
    p.set_defaults(func=join_start)
    for name, func in (("status", join_status), ("cancel", join_cancel)):
        p = join.add_parser(name)
        p.add_argument("task", type=int)
        p.set_defaults(func=func)

    activity = sub.add_parser("activity", help="idle-time account activity").add_subparsers(required=True)
    p = activity.add_parser("run", help="one activity session: read chats, view channel posts")
    p.add_argument("account", type=int)
    p.add_argument("--seconds", type=float, default=40, help="time budget of the session")
    p.add_argument("--scope", default=ActivityScope.BOTH.value, choices=[s.value for s in ActivityScope])
    p.add_argument("--chats", type=int, nargs="+", help="chat ids from `chats list` for --scope selected")
    p.add_argument("--reaction-chance", type=int, default=0, help="%% of messages to react to (0: none)")
    p.set_defaults(func=activity_run)

    campaign = sub.add_parser("campaign").add_subparsers(required=True)
    p = campaign.add_parser("ai", help="AI generation: a fresh post from a template for every run (ADR-015)")
    p.add_argument("id", type=int)
    p.add_argument("--template", type=int, help="template id from `ai template list`")
    p.add_argument("--mode", choices=[m.value for m in CampaignAiMode], help="approval (default) / auto / off")
    p.add_argument("--buffer", type=int, help="posts prepared ahead (1-10)")
    p.add_argument("--generate", action="store_true", help="fill the buffer now (otherwise the worker does it)")
    p.set_defaults(func=campaign_ai)
    p = campaign.add_parser("review", help="AI posts of the campaign waiting for approval")
    p.add_argument("id", type=int)
    p.set_defaults(func=campaign_review)
    p = campaign.add_parser("activity", help="show / change idle activity settings of a campaign")
    p.add_argument("id", type=int)
    switch = p.add_mutually_exclusive_group()
    switch.add_argument("--on", action="store_true")
    switch.add_argument("--off", action="store_true")
    p.add_argument("--pause", type=int, nargs=2, metavar=("MIN", "MAX"), help="seconds between sends of one account")
    p.add_argument("--scope", choices=[s.value for s in ActivityScope])
    p.add_argument("--reaction-chance", type=int, help="%%")
    p.add_argument("--chats", type=int, nargs="+", help="chat ids for --scope selected")
    p.set_defaults(func=campaign_activity)

    inter = sub.add_parser("interaction", help="account interaction (ADR-020)").add_subparsers(required=True)
    group_cmd = inter.add_parser("group").add_subparsers(required=True)
    p = group_cmd.add_parser("create")
    p.add_argument("--user", type=int, required=True)
    p.add_argument("--accounts", type=int, nargs="+", required=True)
    p.add_argument("--name", default="Group")
    p.add_argument(
        "--intensity", default=InteractionIntensity.MEDIUM.value, choices=[i.value for i in InteractionIntensity]
    )
    p.add_argument("--language", help="dialog language, e.g. uk / es; default: each account its own language")
    p.set_defaults(func=interaction_group_create)
    for command in ("start", "pause", "stop", "status"):
        p = group_cmd.add_parser(command)
        p.add_argument("group", type=int)
        p.set_defaults(func=interaction_group_control, command=command)
    p = group_cmd.add_parser("set", help="intensity, working hours, time zone")
    p.add_argument("group", type=int)
    p.add_argument("--intensity", choices=[i.value for i in InteractionIntensity])
    p.add_argument("--hours", type=int, nargs=2, metavar=("FROM", "TO"), help="working hours; equal = around the clock")
    p.add_argument("--tz", help="time zone, e.g. Europe/Kyiv")
    p.set_defaults(func=interaction_group_set)
    p = group_cmd.add_parser("language", help="set dialog language of a group ('account' = each account its own)")
    p.add_argument("group", type=int)
    p.add_argument("language")
    p.set_defaults(func=interaction_group_language)
    p = inter.add_parser("persona", help="show (generate on first use) the account's AI persona")
    p.add_argument("account", type=int)
    p.add_argument("--regenerate", action="store_true")
    p.add_argument("--hint", help="wishes for the persona, e.g. 'student, likes football'")
    p.set_defaults(func=interaction_persona)
    p = inter.add_parser("talk", help="live check: AI dialog between two accounts of a group")
    p.add_argument("group", type=int)
    p.add_argument("--from", dest="sender", type=int, required=True)
    p.add_argument("--to", dest="receiver", type=int, required=True)
    p.add_argument("--turns", type=int, default=4)
    p.add_argument("--reaction-chance", type=int, help="%% of replies with a reaction to the partner's last message")
    p.set_defaults(func=interaction_talk)

    profile = sub.add_parser("profile", help="bulk profile editing of accounts").add_subparsers(required=True)
    p = profile.add_parser("new", help="draft for accounts; templates may use {n}, {first_name}, {brand}...")
    p.add_argument("--user", type=int, required=True)
    p.add_argument("--accounts", type=int, nargs="+", required=True)
    for opt in ("first", "last", "bio", "username"):
        p.add_argument(f"--{opt}", help="template; '' clears the field (not for --first)")
    p.add_argument("--var", action="append", help="variable for templates, e.g. brand=Acme (repeatable)")
    p.add_argument("--note")
    p.set_defaults(func=profile_cmd, command="new")
    p = profile.add_parser("ai", help="fill names and bios of a draft by AI")
    p.add_argument("batch", type=int)
    p.add_argument("--user", type=int, required=True)
    p.add_argument("--describe", required=True, help="who the accounts are: brand, role, tone")
    p.add_argument("--language")
    p.add_argument("--usernames", action="store_true", help="also suggest usernames")
    p.set_defaults(func=profile_cmd, command="ai")
    p = profile.add_parser("avatars", help="distribute uploaded photos (media ids) over the accounts")
    p.add_argument("batch", type=int)
    p.add_argument("--user", type=int, required=True)
    p.add_argument("--media", type=int, nargs="+", required=True)
    p.set_defaults(func=profile_cmd, command="avatars")
    p = profile.add_parser("set", help="edit one value of the preview ('-' = keep the current value)")
    p.add_argument("batch", type=int)
    p.add_argument("--user", type=int, required=True)
    p.add_argument("--item", type=int, required=True)
    p.add_argument("--field", required=True, choices=profiles.FIELDS)
    p.add_argument("--value", required=True)
    p.set_defaults(func=profile_cmd, command="set")
    for command, help_ in (("show", "preview / result"), ("apply", "queue the changes (the worker applies them)"),
                           ("rollback", "bring back the old values of an applied batch")):  # fmt: skip
        p = profile.add_parser(command, help=help_)
        p.add_argument("batch", type=int)
        p.add_argument("--user", type=int, required=True)
        p.add_argument("--now", action="store_true", help="apply right here instead of the worker")
        p.set_defaults(func=profile_cmd, command=command)

    args = parser.parse_args()
    try:
        asyncio.run(args.func(args))
    except acc.AccountError as exc:
        sys.exit(f"Error: {exc}")
    except AiError as exc:
        sys.exit(f"AI error {exc.code}: {exc}")
    except (
        LinkError,
        JoinTaskError,
        interaction.InteractionError,
        ai_campaign.AiCampaignError,
        profiles.ProfileError,
    ) as exc:
        sys.exit(f"Error: {exc}")


if __name__ == "__main__":
    main()
