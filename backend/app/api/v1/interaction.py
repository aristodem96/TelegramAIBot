from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select

from app.api.deps import CurrentUser, Db, Paging, get_owned_or_404, get_throttle
from app.api.errors import ApiError, NotFound
from app.api.limits import check_ai_rate
from app.api.naming import account_name
from app.models import InteractionGroup, InteractionMember, InteractionMessage, InteractionPair, TgAccount
from app.models.enums import AccountStatus, InteractionGroupStatus, InteractionMemberStatus, InteractionPairStatus
from app.schemas.common import Page
from app.schemas.interaction import (
    DialogMessages,
    DialogOut,
    GroupCreate,
    GroupDetail,
    GroupOut,
    GroupUpdate,
    MemberOut,
    MembersAdd,
    MessageOut,
    PersonaGenerate,
    PersonaOut,
    PersonaUpdate,
    StopOut,
)
from app.services.auth import Throttle
from app.services.billing.limits import require_running
from app.services.interaction import scheduler, service
from app.services.settings import account_limits

router = APIRouter(prefix="/interaction", tags=["interaction"])


def _now() -> datetime:
    return datetime.now(UTC)


async def _group(db: Db, user_id: int, group_id: int) -> InteractionGroup:
    return await get_owned_or_404(db, InteractionGroup, group_id, user_id)


# ---- numbers shown next to a group ----


async def _sent_24h(db: Db, account_ids: list[int], now: datetime) -> dict[int, int]:
    if not account_ids:
        return {}
    rows = await db.execute(
        select(InteractionMessage.sender_account_id, func.count())
        .where(
            InteractionMessage.sender_account_id.in_(account_ids),
            InteractionMessage.created_at >= now - timedelta(days=1),
        )
        .group_by(InteractionMessage.sender_account_id)
    )
    return dict(rows.all())


async def _started_24h(db: Db, account_ids: list[int], now: datetime) -> dict[int, int]:
    """New dialogs each account started in the last 24 hours, in any group (the per-account limit)."""
    if not account_ids:
        return {}
    rows = await db.execute(
        select(InteractionPair.started_by, func.count())
        .where(InteractionPair.started_by.in_(account_ids), InteractionPair.created_at >= now - timedelta(days=1))
        .group_by(InteractionPair.started_by)
    )
    return dict(rows.all())


async def _group_stats(db: Db, groups: list[InteractionGroup], now: datetime) -> dict[int, dict]:  # type: ignore[type-arg]
    ids = [g.id for g in groups]
    if not ids:
        return {}
    messages = dict(
        (
            await db.execute(
                select(InteractionMessage.group_id, func.count())
                .where(InteractionMessage.group_id.in_(ids), InteractionMessage.created_at >= now - timedelta(days=1))
                .group_by(InteractionMessage.group_id)
            )
        ).all()
    )
    dialogs = dict(
        (
            await db.execute(
                select(InteractionPair.group_id, func.count())
                .where(InteractionPair.group_id.in_(ids), InteractionPair.status == InteractionPairStatus.ACTIVE)
                .group_by(InteractionPair.group_id)
            )
        ).all()
    )
    account_ids = {m.account_id for g in groups for m in g.members}
    accounts = {a.id: a for a in await db.scalars(select(TgAccount).where(TgAccount.id.in_(account_ids)))}
    out = {}
    for g in groups:
        working = [m for m in g.members if _works(m, accounts.get(m.account_id), now)]
        out[g.id] = dict(
            members_total=len(g.members),
            members_active=len(working),
            pair_actions=len(working) >= 2,
            working_now=scheduler.in_working_hours(g, now),
            messages_24h=messages.get(g.id, 0),
            dialogs_active=dialogs.get(g.id, 0),
        )
    return out


def _works(member: InteractionMember, account: TgAccount | None, now: datetime) -> bool:
    """Takes part now: the member is in, not paused, the account is connected and not paused."""
    if account is None or member.status != InteractionMemberStatus.ACTIVE:
        return False
    if member.paused_until and member.paused_until > now:
        return False
    return account.status == AccountStatus.ACTIVE and not (account.paused_until and account.paused_until > now)


def _picked(a: TgAccount) -> int | None:
    picks = a.browse_picks or {}
    return None if "chat_ids" not in picks else len(picks["chat_ids"])


def _group_fields(g: InteractionGroup) -> dict:  # type: ignore[type-arg]
    return dict(
        id=g.id,
        name=g.name,
        status=g.status,
        intensity=g.intensity,
        active_from_hour=g.active_from_hour,
        active_to_hour=g.active_to_hour,
        timezone=g.timezone,
        language=g.language,
        ends_at=g.ends_at,
        started_at=g.started_at,
        created_at=g.created_at,
        browse_enabled=g.browse_enabled,
        browse_scope=g.browse_scope.value,
        browse_reaction_chance=g.browse_reaction_chance,
        browse_reaction_default=scheduler.PACES[g.intensity].browse_reaction_chance,
    )


async def _detail(db: Db, group: InteractionGroup) -> GroupDetail:
    await db.refresh(group, ["members"])
    now = _now()
    stats = (await _group_stats(db, [group], now))[group.id]
    ids = [m.account_id for m in group.members]
    accounts = {a.id: a for a in await db.scalars(select(TgAccount).where(TgAccount.id.in_(ids)))} if ids else {}
    sent = await _sent_24h(db, ids, now)
    started = await _started_24h(db, ids, now)
    dialogs: dict[int, int] = {}
    for pair in await db.scalars(
        select(InteractionPair).where(
            InteractionPair.group_id == group.id, InteractionPair.status == InteractionPairStatus.ACTIVE
        )
    ):
        for account_id in (pair.account_a_id, pair.account_b_id):
            dialogs[account_id] = dialogs.get(account_id, 0) + 1
    members = []
    for m in sorted(group.members, key=lambda m: m.account_id):
        a = accounts[m.account_id]
        members.append(
            MemberOut(
                account_id=a.id,
                account_name=account_name(a),
                account_username=a.username,
                account_status=a.status,
                account_paused_until=a.paused_until,
                status=m.status,
                left_reason=m.left_reason,
                paused_until=m.paused_until,
                next_action_at=m.next_action_at,
                last_step_at=m.last_step_at,
                last_step=m.last_step,
                last_step_note=m.last_step_note,
                sent_24h=sent.get(a.id, 0),
                dialogs_started_24h=started.get(a.id, 0),
                active_dialogs=dialogs.get(a.id, 0),
                has_persona=bool(a.persona),
                browse_chats=_picked(a),
                browse_topics=list((a.browse_picks or {}).get("topics") or []),
            )
        )
    limits = await account_limits(db)
    return GroupDetail(
        **_group_fields(group),
        **stats,
        members=members,
        max_messages_per_day=limits["interaction_max_messages_per_day"],
        max_new_dialogs_per_day=limits["interaction_max_new_dialogs_per_day"],
    )


# ---- groups ----


@router.get("/groups")
async def list_groups(
    user: CurrentUser,
    db: Db,
    paging: Paging,
    status: Annotated[list[InteractionGroupStatus] | None, Query()] = None,
) -> Page[GroupOut]:
    where = [InteractionGroup.user_id == user.id]
    if status:
        where.append(InteractionGroup.status.in_(status))
    total = await db.scalar(select(func.count()).select_from(InteractionGroup).where(*where)) or 0
    groups = list(
        await db.scalars(
            select(InteractionGroup)
            .where(*where)
            .order_by(InteractionGroup.id.desc())
            .limit(paging.limit)
            .offset(paging.offset)
        )
    )
    stats = await _group_stats(db, groups, _now())
    return Page[GroupOut](
        items=[GroupOut(**_group_fields(g), **stats[g.id]) for g in groups],
        total=total,
        limit=paging.limit,
        offset=paging.offset,
    )


@router.post("/groups", status_code=201)
async def create_group(body: GroupCreate, user: CurrentUser, db: Db) -> GroupDetail:
    """A group of accounts that talk to each other. It starts paused: set it up, then `start`."""
    group = await service.create_group(
        db, user.id, body.name, body.account_ids, intensity=body.intensity, language=body.language
    )
    await service.configure_group(
        group,
        active_from_hour=body.active_from_hour,
        active_to_hour=body.active_to_hour,
        timezone=body.timezone or user.timezone,
        ends_at=body.ends_at,
        browse_enabled=body.browse_enabled,
        browse_scope=body.browse_scope,
        browse_reaction_chance=body.browse_reaction_chance,
    )
    await db.commit()
    return await _detail(db, group)


@router.get("/groups/{group_id}")
async def get_group(group_id: int, user: CurrentUser, db: Db) -> GroupDetail:
    return await _detail(db, await _group(db, user.id, group_id))


@router.patch("/groups/{group_id}")
async def update_group(group_id: int, body: GroupUpdate, user: CurrentUser, db: Db) -> GroupDetail:
    """Only the sent fields change; a running group uses them from its next step."""
    group = await _group(db, user.id, group_id)
    changes = {f: getattr(body, f) for f in body.model_fields_set}
    await service.configure_group(group, **changes)
    await db.commit()
    return await _detail(db, group)


@router.delete("/groups/{group_id}", status_code=204)
async def delete_group(group_id: int, user: CurrentUser, db: Db) -> None:
    """Deletes the group with its dialogs and journal. 409 `GROUP_ACTIVE` while it runs."""
    await service.delete_group(db, await _group(db, user.id, group_id))
    await db.commit()


@router.post("/groups/{group_id}/start")
async def start_group(group_id: int, user: CurrentUser, db: Db) -> GroupDetail:
    """Members begin acting inside the working hours, spread over a few minutes."""
    group = await _group(db, user.id, group_id)
    await require_running(db, user.id)  # 402 SUBSCRIPTION_EXPIRED after the grace period
    if not any(m.status == InteractionMemberStatus.ACTIVE for m in group.members):
        raise ApiError(409, "GROUP_EMPTY", "The group has no active members")
    if group.ends_at is not None and group.ends_at <= _now():
        raise ApiError(422, "ENDS_AT_IN_PAST", "The end time of the group has passed")
    await scheduler.start_group(db, group)
    await db.commit()
    return await _detail(db, group)


@router.post("/groups/{group_id}/pause")
async def pause_group(group_id: int, user: CurrentUser, db: Db) -> GroupDetail:
    """Nobody acts until `start`; open dialogs stay."""
    group = await _group(db, user.id, group_id)
    await scheduler.pause_group(db, group)
    await db.commit()
    return await _detail(db, group)


@router.post("/groups/{group_id}/stop")
async def stop_group(group_id: int, user: CurrentUser, db: Db) -> StopOut:
    """Like pause, and the open dialogs are closed (a restart begins with new topics)."""
    group = await _group(db, user.id, group_id)
    closed = await scheduler.stop_group(db, group)
    await db.commit()
    return StopOut(closed_dialogs=closed, group=await _detail(db, group))


# ---- members ----


@router.post("/groups/{group_id}/members")
async def add_members(group_id: int, body: MembersAdd, user: CurrentUser, db: Db) -> GroupDetail:
    """Adds accounts; one that left comes back. In a running group a new member starts within a minute."""
    group = await _group(db, user.id, group_id)
    await service.add_members(db, group, body.account_ids)
    await db.commit()
    return await _detail(db, group)


@router.delete("/groups/{group_id}/members/{account_id}")
async def remove_member(group_id: int, account_id: int, user: CurrentUser, db: Db) -> GroupDetail:
    """Takes the account out and closes its dialogs."""
    group = await _group(db, user.id, group_id)
    await service.remove_member(db, group, account_id)
    await db.commit()
    return await _detail(db, group)


# ---- personas ----


async def _persona_out(db: Db, user_id: int, account_id: int) -> PersonaOut:
    account = await get_owned_or_404(db, TgAccount, account_id, user_id)
    return PersonaOut(
        account_id=account.id,
        account_name=account_name(account),
        persona=account.persona,
        default_language=service.lang_code(account),
    )


@router.get("/personas/{account_id}")
async def get_persona(account_id: int, user: CurrentUser, db: Db) -> PersonaOut:
    """How the account writes in dialogs. Empty until the account takes part in a group or one is generated."""
    return await _persona_out(db, user.id, account_id)


@router.patch("/personas/{account_id}")
async def update_persona(account_id: int, body: PersonaUpdate, user: CurrentUser, db: Db) -> PersonaOut:
    """Edit by hand: the sent fields replace the old ones, the rest stays."""
    account = await get_owned_or_404(db, TgAccount, account_id, user.id)
    service.update_persona(account, {f: getattr(body, f) for f in body.model_fields_set})
    await db.commit()
    return await _persona_out(db, user.id, account_id)


@router.post("/personas/{account_id}/generate")
async def generate_persona(
    account_id: int,
    body: PersonaGenerate,
    user: CurrentUser,
    db: Db,
    throttle: Annotated[Throttle, Depends(get_throttle)],
) -> PersonaOut:
    """The AI writes a new persona (replacing the old one); `hint` is your wish, e.g. "a calm book lover"."""
    account = await get_owned_or_404(db, TgAccount, account_id, user.id)
    await check_ai_rate(user.id, throttle, db)
    await service.ensure_persona(db, account, regenerate=True, hint=(body.hint or "").strip() or None)
    await db.commit()
    return await _persona_out(db, user.id, account_id)


# ---- journal ----


def _dialog_out(pair: InteractionPair, names: dict[int, str]) -> DialogOut:
    return DialogOut(
        id=pair.id,
        account_a_id=pair.account_a_id,
        account_a_name=names.get(pair.account_a_id, f"#{pair.account_a_id}"),
        account_b_id=pair.account_b_id,
        account_b_name=names.get(pair.account_b_id, f"#{pair.account_b_id}"),
        status=pair.status,
        topic=pair.topic,
        language=pair.language,
        messages_count=pair.messages_count,
        last_message_at=pair.last_message_at,
        created_at=pair.created_at,
        closed_at=pair.closed_at,
    )


async def _names(db: Db, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    return {a.id: account_name(a) for a in await db.scalars(select(TgAccount).where(TgAccount.id.in_(ids)))}


@router.get("/groups/{group_id}/dialogs")
async def list_dialogs(
    group_id: int,
    user: CurrentUser,
    db: Db,
    paging: Paging,
    status: Annotated[InteractionPairStatus | None, Query()] = None,
    account_id: Annotated[int | None, Query(description="Dialogs of this account")] = None,
    with_messages: Annotated[bool, Query(description="Only dialogs where something was written")] = True,
) -> Page[DialogOut]:
    """Dialogs of the group, the latest activity first."""
    group = await _group(db, user.id, group_id)
    where = [InteractionPair.group_id == group.id]
    if status is not None:
        where.append(InteractionPair.status == status)
    if account_id is not None:
        where.append(or_(InteractionPair.account_a_id == account_id, InteractionPair.account_b_id == account_id))
    if with_messages:
        where.append(InteractionPair.messages_count > 0)
    total = await db.scalar(select(func.count()).select_from(InteractionPair).where(*where)) or 0
    pairs = list(
        await db.scalars(
            select(InteractionPair)
            .where(*where)
            .order_by(
                func.coalesce(InteractionPair.last_message_at, InteractionPair.created_at).desc(),
                InteractionPair.id.desc(),
            )
            .limit(paging.limit)
            .offset(paging.offset)
        )
    )
    names = await _names(db, {a for p in pairs for a in (p.account_a_id, p.account_b_id)})
    return Page[DialogOut](
        items=[_dialog_out(p, names) for p in pairs], total=total, limit=paging.limit, offset=paging.offset
    )


@router.get("/dialogs/{dialog_id}")
async def get_dialog(
    dialog_id: int, user: CurrentUser, db: Db, limit: Annotated[int, Query(ge=1, le=500)] = 200
) -> DialogMessages:
    """The lines of one dialog in the order they were written (the AI's replies as they were sent)."""
    pair = await db.get(InteractionPair, dialog_id)
    group = await db.get(InteractionGroup, pair.group_id) if pair else None
    if pair is None or group is None or group.user_id != user.id:
        raise NotFound("Dialog")
    rows = list(
        await db.scalars(
            select(InteractionMessage)
            .where(InteractionMessage.pair_id == pair.id)
            .order_by(InteractionMessage.created_at, InteractionMessage.id)
            .limit(limit)
        )
    )
    names = await _names(db, {pair.account_a_id, pair.account_b_id})
    return DialogMessages(
        dialog=_dialog_out(pair, names),
        messages=[
            MessageOut(
                id=m.id,
                sender_account_id=m.sender_account_id,
                sender_name=names.get(m.sender_account_id, f"#{m.sender_account_id}"),
                text=m.text,
                ai_tokens=m.ai_tokens,
                created_at=m.created_at,
            )
            for m in rows
        ],
    )
