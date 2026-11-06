"""Services added for the web panel (step 4.0b): posts, manual retry, account switch-off, events, personas, members."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.models import (
    AccountEvent,
    Campaign,
    CampaignPost,
    Chat,
    InteractionMember,
    InteractionPair,
    MediaFile,
    Post,
    Publication,
    TgAccount,
    User,
)
from app.models.enums import (
    AccountEventType,
    AccountStatus,
    CampaignStatus,
    ChatType,
    InteractionGroupStatus,
    InteractionMemberStatus,
    InteractionPairStatus,
    PublicationStatus,
)
from app.services import events
from app.services.errors import ServiceError
from app.services.interaction import service as interaction
from app.services.interaction.service import InteractionError
from app.services.posting import posts as post_service
from app.services.posting import publications
from app.services.posting.formatting import FormatError
from app.services.posting.posts import PostError
from app.services.posting.publications import PublicationError
from app.services.telegram import accounts as account_service
from app.services.telegram.accounts import AccountError

NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)


@pytest.fixture
async def w(db):
    a, b = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()
    a1, a2, a3 = (TgAccount(user_id=a.id, tg_user_id=i, session_enc="x", first_name=f"A{i}") for i in (1, 2, 3))
    b1 = TgAccount(user_id=b.id, tg_user_id=9, session_enc="x")
    g = Chat(tg_chat_id=-1001, type=ChatType.SUPERGROUP, title="G")
    media = MediaFile(
        user_id=a.id, kind="photo", filename="a.jpg", mime_type="image/jpeg", size=10, sha256="1", storage_key="k"
    )
    foreign_media = MediaFile(
        user_id=b.id, kind="photo", filename="b.jpg", mime_type="image/jpeg", size=10, sha256="2", storage_key="k2"
    )
    db.add_all([a1, a2, a3, b1, g, media, foreign_media])
    await db.commit()
    return type("W", (), dict(a=a, b=b, a1=a1, a2=a2, a3=a3, b1=b1, g=g, media=media, foreign_media=foreign_media))


def publication(w, post, status=PublicationStatus.FAILED, **kw) -> Publication:
    return Publication(
        user_id=w.a.id, account_id=w.a1.id, chat_id=w.g.id, post_id=post.id, scheduled_at=NOW, status=status, **kw
    )


# --- posts ------------------------------------------------------------------------------------------------------------


async def test_create_post_parses_html_and_media(db, w):
    post = await post_service.create_post(
        db, w.a.id, '<b>Hi</b> <tg-emoji emoji-id="5">😀</tg-emoji>', title=" T ", media_ids=[w.media.id, w.media.id]
    )
    assert post.text == "Hi 😀" and post.title == "T" and post.has_premium_content
    assert [m["media_id"] for m in post.media] == [w.media.id]
    assert {e["type"] for e in post.entities} == {"bold", "custom_emoji"}


async def test_create_post_errors(db, w):
    with pytest.raises(FormatError):
        await post_service.create_post(db, w.a.id, "<b>unclosed")
    with pytest.raises(PostError) as exc:
        await post_service.create_post(db, w.a.id, "  ")
    assert exc.value.code == "POST_EMPTY"
    with pytest.raises(PostError) as exc:
        await post_service.create_post(db, w.a.id, "x", media_ids=[w.foreign_media.id])
    assert (exc.value.code, exc.value.kind) == ("MEDIA_NOT_FOUND", "not_found")


async def test_media_only_post_is_allowed(db, w):
    post = await post_service.create_post(db, w.a.id, "", media_ids=[w.media.id])
    assert post.text == "" and len(post.media) == 1


async def test_update_post_changes_only_given_parts(db, w):
    post = await post_service.create_post(db, w.a.id, "<i>old</i>", title="keep", media_ids=[w.media.id])
    await post_service.update_post(db, post, html='<tg-emoji emoji-id="7">🔥</tg-emoji> new')
    assert post.text == "🔥 new" and post.has_premium_content and post.title == "keep" and post.media
    await post_service.update_post(db, post, title=None, media_ids=[], premium_fallback=True)
    assert post.title is None and post.media == [] and post.premium_fallback is True
    with pytest.raises(PostError) as exc:
        await post_service.update_post(db, post, html="")
    assert exc.value.code == "POST_EMPTY"


async def test_blocked_post_cannot_be_edited(db, w):
    post = await post_service.create_post(db, w.a.id, "x")
    post.is_blocked = True
    with pytest.raises(PostError) as exc:
        await post_service.update_post(db, post, html="y")
    assert (exc.value.code, exc.value.kind) == ("POST_BLOCKED", "conflict")


async def test_delete_post_rules(db, w):
    free = await post_service.create_post(db, w.a.id, "free")
    await post_service.delete_post(db, free)
    assert await db.get(Post, free.id) is None

    used = await post_service.create_post(db, w.a.id, "used")
    camp = Campaign(user_id=w.a.id, name="c", status=CampaignStatus.PAUSED)
    db.add(camp)
    await db.flush()
    db.add(CampaignPost(campaign_id=camp.id, post_id=used.id))
    await db.flush()
    with pytest.raises(PostError) as exc:
        await post_service.delete_post(db, used)
    assert exc.value.code == "POST_IN_USE"
    camp.status = CampaignStatus.FINISHED  # a finished campaign no longer holds the post
    await post_service.delete_post(db, used)
    assert await db.get(Post, used.id) is None


async def test_delete_post_with_history(db, w):
    post = await post_service.create_post(db, w.a.id, "sent")
    db.add(publication(w, post, PublicationStatus.SENT))
    await db.flush()
    with pytest.raises(PostError) as exc:
        await post_service.delete_post(db, post)
    assert exc.value.code == "POST_HAS_HISTORY" and exc.value.params == {"count": 1}
    await post_service.delete_post(db, post, with_history=True)
    assert await db.scalar(select(Publication)) is None


async def test_delete_post_with_queued_send_is_refused_even_with_history(db, w):
    post = await post_service.create_post(db, w.a.id, "queued")
    db.add(publication(w, post, PublicationStatus.RETRY))
    await db.flush()
    with pytest.raises(PostError) as exc:
        await post_service.delete_post(db, post, with_history=True)
    assert exc.value.code == "POST_IN_USE"


# --- manual retry -----------------------------------------------------------------------------------------------------


async def test_retry_failed_publication(db, w):
    post = await post_service.create_post(db, w.a.id, "x")
    pub = publication(w, post, attempts=5, error_code="CHAT_WRITE_FORBIDDEN", error_text="no")
    db.add(pub)
    await db.flush()
    await publications.retry_publication(db, pub, NOW)
    assert (pub.status, pub.scheduled_at, pub.attempts, pub.error_code, pub.error_text) == (
        PublicationStatus.PENDING,
        NOW,
        0,
        None,
        None,
    )


@pytest.mark.parametrize("status", [PublicationStatus.SENT, PublicationStatus.PENDING, PublicationStatus.RETRY])
async def test_retry_only_failed_or_skipped(db, w, status):
    post = await post_service.create_post(db, w.a.id, "x")
    pub = publication(w, post, status)
    db.add(pub)
    await db.flush()
    with pytest.raises(PublicationError) as exc:
        await publications.retry_publication(db, pub)
    assert (exc.value.code, exc.value.kind) == ("PUBLICATION_NOT_RETRYABLE", "conflict")


async def test_retry_refused_for_blocked_post_or_dead_account(db, w):
    post = await post_service.create_post(db, w.a.id, "x")
    pub = publication(w, post, PublicationStatus.SKIPPED)
    db.add(pub)
    await db.flush()
    w.a1.status = AccountStatus.DEAD
    with pytest.raises(PublicationError) as exc:
        await publications.retry_publication(db, pub)
    assert exc.value.code == "ACCOUNT_NOT_ACTIVE"
    w.a1.status, post.is_blocked = AccountStatus.ACTIVE, True
    with pytest.raises(PublicationError) as exc:
        await publications.retry_publication(db, pub)
    assert exc.value.code == "POST_BLOCKED"


# --- accounts and events ----------------------------------------------------------------------------------------------


async def test_deactivate_and_dead_account(db, w):
    w.a1.paused_until = NOW
    await account_service.deactivate_account(db, w.a1, w.a.id)
    assert w.a1.status == AccountStatus.DISCONNECTED and w.a1.paused_until is None
    await account_service.deactivate_account(db, w.a1, w.a.id)  # idempotent: no second event
    await db.commit()
    log, total = await events.list_account_events(db, w.a1.id)
    assert total == 1 and log[0].type == AccountEventType.STATUS_CHANGED and log[0].data["new"] == "disconnected"

    w.a2.status = AccountStatus.DEAD
    with pytest.raises(AccountError):
        await account_service.deactivate_account(db, w.a2, w.a.id)


async def test_reactivate_requires_disconnected(db, w):
    with pytest.raises(AccountError):
        await account_service.reactivate_account(db, w.a1, w.a.id)


async def test_list_events_newest_first_with_filter_and_paging(db, w):
    for i, kind in enumerate([AccountEventType.CONNECTED, AccountEventType.FLOOD_WAIT, AccountEventType.FLOOD_WAIT]):
        db.add(AccountEvent(account_id=w.a1.id, type=kind, data={"i": i}, created_at=NOW + timedelta(minutes=i)))
    db.add(AccountEvent(account_id=w.a2.id, type=AccountEventType.ERROR, created_at=NOW))
    await db.commit()
    items, total = await events.list_account_events(db, w.a1.id)
    assert total == 3 and [e.data["i"] for e in items] == [2, 1, 0]
    items, total = await events.list_account_events(db, w.a1.id, types=[AccountEventType.FLOOD_WAIT], limit=1, offset=1)
    assert total == 2 and [e.data["i"] for e in items] == [1]


# --- personas and group members ---------------------------------------------------------------------------------------


async def test_edit_persona_merges_and_validates(db, w):
    w.a1.persona = {"language": "uk", "style": "calm", "interests": ["chess"], "message_length": "short"}
    result = interaction.update_persona(
        w.a1, {"style": " lively ", "interests": ["cats", " ", "tea"], "emoji": "often", "language": "ES-es"}
    )
    assert result == {
        "language": "es",
        "style": "lively",
        "interests": ["cats", "tea"],
        "message_length": "short",
        "emoji": "often",
    }
    for bad in ({"emoji": "lots"}, {"message_length": "long"}, {"mood": "x"}, {"language": ""}, {"style": "x" * 501}):
        with pytest.raises(InteractionError):
            interaction.update_persona(w.a1, bad)
    assert w.a1.persona["emoji"] == "often"  # a refused edit changes nothing


async def new_group(db, w, ids, status=InteractionGroupStatus.PAUSED):
    group = await interaction.create_group(db, w.a.id, "G", ids)
    group.status = status
    await db.commit()
    return group


async def test_add_members(db, w):
    group = await new_group(db, w, [w.a1.id])
    added = await interaction.add_members(db, group, [w.a1.id, w.a2.id, w.a2.id])
    assert [m.account_id for m in added] == [w.a2.id]  # a1 is already active
    assert added[0].next_action_at is None  # the group is paused: nothing is scheduled
    with pytest.raises(InteractionError):
        await interaction.add_members(db, group, [w.b1.id])  # another user's account


async def test_add_member_to_running_group_starts_soon(db, w):
    group = await new_group(db, w, [w.a1.id], InteractionGroupStatus.ACTIVE)
    group.active_from_hour = group.active_to_hour = 0  # around the clock
    (member,) = await interaction.add_members(db, group, [w.a2.id])
    assert member.next_action_at is not None
    assert member.next_action_at - datetime.now(UTC) < timedelta(seconds=75)


async def test_returning_member_is_reactivated(db, w):
    group = await new_group(db, w, [w.a1.id, w.a2.id])
    member = next(m for m in group.members if m.account_id == w.a2.id)
    member.status, member.left_reason = InteractionMemberStatus.LEFT, "FLOOD_WAIT"
    member.paused_until = NOW
    await interaction.add_members(db, group, [w.a2.id])
    assert (member.status, member.left_reason, member.paused_until) == (InteractionMemberStatus.ACTIVE, None, None)
    assert len(group.members) == 2  # the same row, not a duplicate


async def test_remove_member_closes_its_dialogs(db, w):
    group = await new_group(db, w, [w.a1.id, w.a2.id, w.a3.id])
    a, b = sorted((w.a1.id, w.a2.id))
    c = sorted((w.a1.id, w.a3.id))
    db.add_all(
        [
            InteractionPair(group_id=group.id, account_a_id=a, account_b_id=b),
            InteractionPair(group_id=group.id, account_a_id=c[0], account_b_id=c[1]),
        ]
    )
    await db.commit()
    assert await interaction.remove_member(db, group, w.a1.id) == 2
    await db.commit()
    assert {m.account_id for m in group.members} == {w.a2.id, w.a3.id}
    assert await db.scalar(select(InteractionMember).where(InteractionMember.account_id == w.a1.id)) is None
    pairs = list(await db.scalars(select(InteractionPair)))
    assert all(p.status == InteractionPairStatus.CLOSED for p in pairs)
    with pytest.raises(InteractionError):
        await interaction.remove_member(db, group, w.a1.id)


def test_service_error_defaults():
    err = ServiceError("x")
    assert (err.code, err.kind, err.params) == ("SERVICE_ERROR", "invalid", {})
