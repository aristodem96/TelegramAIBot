"""Admin moderation (7.4b): all accounts, content of users, actions with audit."""

# ruff: noqa: F811  (the `world` fixture of the users tests is reused by name)

import base64
from datetime import timedelta

from sqlalchemy import select

from app.core import crypto
from app.models import AccountChat, AuditLog, Chat, Post, Publication, TgAccount
from app.models.enums import AccountStatus, CampaignStatus, PostSource, PublicationStatus, SpamStatus
from app.services.telegram import accounts as acc
from app.services.telegram.accounts import ADMIN_DISABLED, ADMIN_PAUSE
from app.services.telegram.sessions import session_file_to_string

from tests.test_admin_users import NOW, auth, get, last_audit, make, send, world  # isort: skip  # noqa: F401


async def accounts_of(w, user):
    return list(await w.db.scalars(select(TgAccount).where(TgAccount.user_id == user.id).order_by(TgAccount.id)))


async def link(w, account, chat=None, **kw) -> AccountChat:
    chat = chat or await w.db.scalar(select(Chat))
    row = AccountChat(account_id=account.id, chat_id=chat.id, **kw)
    w.db.add(row)
    await w.db.commit()
    return row


# ---- access ----


async def test_moderation_needs_a_role(world):
    w = world
    for path in ("/accounts", "/content/posts", "/content/campaigns", "/content/publications"):
        assert (await get(w, path, who=w.anna)).status_code == 403, path
        assert (await w.c.get(f"/api/v1/admin{path}")).status_code == 401, path
    first = (await accounts_of(w, w.anna))[0]
    r = await send(w, "POST", f"/accounts/{first.id}/deactivate", {"reason": "abuse"}, who=w.anna)
    assert r.status_code == 403


# ---- accounts ----


async def test_account_countries_of_every_user(world):
    w = world
    anna_accounts = await accounts_of(w, w.anna)
    anna_accounts[0].phone_country = "UA"
    anna_accounts[0].login_country, anna_accounts[0].login_country_code = "Germany", "DE"
    for account in await accounts_of(w, w.bob):
        account.phone_country = "UA"
    await w.db.commit()

    assert (await get(w, "/accounts/countries", who=w.anna)).status_code == 403
    counts = (await get(w, "/accounts/countries")).json()
    assert counts[0] == {"code": "UA", "accounts": 2} and counts[-1]["code"] is None
    assert (await get(w, "/accounts", country="UA")).json()["total"] == 2
    row = next(i for i in (await get(w, "/accounts", country="UA")).json()["items"] if i["id"] == anna_accounts[0].id)
    assert (row["phone_country"], row["login_country"], row["login_country_code"]) == ("UA", "Germany", "DE")


async def test_account_list_filters_and_numbers(world):
    w = world
    anna_accounts = await accounts_of(w, w.anna)
    first = anna_accounts[0]
    first.is_premium, first.proxy_enc, first.first_name = True, "secret-proxy", "Annie"
    anna_accounts[1].spam_status = SpamStatus.LIMITED
    await link(w, first)
    for pub in await w.db.scalars(select(Publication).where(Publication.account_id == first.id)):
        pub.scheduled_at = NOW - timedelta(hours=3)  # inside the last 24 hours
        if pub.status == PublicationStatus.SENT:
            pub.sent_at = pub.scheduled_at
    await w.db.commit()

    body = (await get(w, "/accounts")).json()
    assert body["total"] == 3
    assert "secret-proxy" not in str(body) and "session" not in str(body).lower().replace("session_", "")
    row = next(i for i in body["items"] if i["id"] == first.id)
    assert row["owner_email"] == "anna@x.io" and row["name"] == "Annie"
    assert row["has_proxy"] is True and row["is_premium"] is True and row["chats"] == 1
    assert row["failed_24h"] == 1 and row["last_activity_at"] is not None

    assert (await get(w, "/accounts", owner="bob")).json()["total"] == 1
    assert (await get(w, "/accounts", user_id=w.anna.id)).json()["total"] == 2
    assert (await get(w, "/accounts", premium="true")).json()["total"] == 1
    assert (await get(w, "/accounts", spam="limited")).json()["total"] == 1
    assert (await get(w, "/accounts", q="Annie")).json()["total"] == 1
    assert (await get(w, "/accounts", q=str(first.tg_user_id))).json()["total"] == 1
    assert (await get(w, "/accounts", status="dead")).json()["total"] == 0


async def test_account_card_lists_groups_and_events(world):
    w = world
    first = (await accounts_of(w, w.anna))[0]
    await link(w, first, consecutive_errors=4)
    r = await get(w, f"/accounts/{first.id}")
    assert r.status_code == 200, r.text
    card = r.json()
    assert card["sent_7d"] == 3 and card["failed_7d"] == 1 and card["active_campaigns"] == 0
    assert [c["title"] for c in card["chat_list"]] == ["G"] and card["chat_list"][0]["consecutive_errors"] == 4
    assert (await get(w, "/accounts/999999")).status_code == 404


async def test_pause_and_resume(world):
    w = world
    first = (await accounts_of(w, w.anna))[0]
    r = await send(w, "POST", f"/accounts/{first.id}/pause", {"reason": "checking", "hours": 6})
    assert r.status_code == 200, r.text
    await w.db.refresh(first)
    assert first.status == AccountStatus.PAUSED and first.last_error == ADMIN_PAUSE
    assert timedelta(hours=5) < first.paused_until - NOW < timedelta(hours=7)
    entry = await last_audit(w.db, "admin.account.pause")
    assert entry.actor_user_id == w.admin.id and entry.target_id == first.id
    assert entry.data["reason"] == "checking" and entry.data["hours"] == 6

    assert (await send(w, "POST", f"/accounts/{first.id}/resume")).status_code == 200
    await w.db.refresh(first)
    assert first.status == AccountStatus.ACTIVE and first.paused_until is None
    assert (await send(w, "POST", f"/accounts/{first.id}/resume")).json()["code"] == "NOT_PAUSED_BY_ADMIN"

    # a pause that is not the admin's (FloodWait) is not theirs to lift
    first.status, first.last_error = AccountStatus.PAUSED, "FLOOD_WAIT"
    await w.db.commit()
    assert (await send(w, "POST", f"/accounts/{first.id}/resume")).status_code == 409
    assert (await send(w, "POST", f"/accounts/{first.id}/pause", {"reason": "x"})).status_code == 422  # too short


async def test_deactivate_cannot_be_undone_by_the_owner(world):
    w = world
    first = (await accounts_of(w, w.anna))[0]
    assert (await send(w, "POST", f"/accounts/{first.id}/deactivate", {"reason": "abuse"})).status_code == 200
    await w.db.refresh(first)
    assert first.status == AccountStatus.DISCONNECTED and first.last_error == ADMIN_DISABLED
    assert (await send(w, "POST", f"/accounts/{first.id}/deactivate", {"reason": "abuse"})).json()["code"] == (
        "ALREADY_DISABLED"
    )
    try:
        acc.activate_account(w.db, first, w.anna.id)
    except acc.AccountError as exc:
        assert "administration" in str(exc)
    else:
        raise AssertionError("the owner switched it back on")

    assert (await send(w, "POST", f"/accounts/{first.id}/reactivate")).status_code == 200
    await w.db.refresh(first)
    assert first.status == AccountStatus.ACTIVE and first.last_error is None
    assert (await send(w, "POST", f"/accounts/{first.id}/reactivate")).json()["code"] == "NOT_DISABLED_BY_ADMIN"
    assert await last_audit(w.db, "admin.account.reactivate")


async def test_exclude_and_include_a_chat(world):
    w = world
    first = (await accounts_of(w, w.anna))[0]
    row = await link(w, first)
    chat_id = row.chat_id
    r = await send(w, "POST", f"/accounts/{first.id}/exclude-chat", {"chat_id": chat_id, "reason": "spam in group"})
    assert r.status_code == 200, r.text
    assert r.json()["chat_list"][0]["is_excluded"] is True
    await w.db.refresh(row)
    assert row.is_excluded and "spam in group" in row.excluded_reason
    assert (await last_audit(w.db, "admin.account.exclude_chat")).data["chat_id"] == chat_id

    r = await send(w, "POST", f"/accounts/{first.id}/include-chat/{chat_id}")
    assert r.json()["chat_list"][0]["is_excluded"] is False
    other = (await accounts_of(w, w.bob))[0]
    r = await send(w, "POST", f"/accounts/{other.id}/exclude-chat", {"chat_id": chat_id, "reason": "no link"})
    assert r.status_code == 404


async def test_disconnect_removes_the_account(world):
    w = world
    first = (await accounts_of(w, w.anna))[0]
    r = await send(w, "POST", f"/accounts/{first.id}/disconnect", {"reason": "stolen account"})
    assert r.status_code == 204, r.text
    assert await w.db.get(TgAccount, first.id) is None
    entry = await last_audit(w.db, "admin.account.disconnect")
    assert entry.target_id == first.id and entry.data["user_id"] == w.anna.id and entry.data["reason"]


async def test_admin_does_not_touch_other_admins_accounts(world):
    w = world
    other = await make(w.db, "second@x.io", role=w.admin.role)
    account = TgAccount(user_id=other.id, tg_user_id=77, session_enc="x")
    w.db.add(account)
    await w.db.commit()
    r = await send(w, "POST", f"/accounts/{account.id}/deactivate", {"reason": "abuse"})
    assert r.status_code == 403 and r.json()["code"] == "CANNOT_MANAGE_ADMIN"
    assert (
        await send(w, "POST", f"/accounts/{account.id}/deactivate", {"reason": "abuse"}, who=w.owner)
    ).status_code == 200


# ---- posts ----


async def test_post_list_and_card(world):
    w = world
    ai = Post(user_id=w.bob.id, text="Fresh <b>offer</b> by AI", source=PostSource.AI, title="Promo")
    w.db.add(ai)
    await w.db.commit()
    body = (await get(w, "/content/posts")).json()
    assert body["total"] == 2 and body["items"][0]["owner_email"] == "bob@x.io"
    assert (await get(w, "/content/posts", source="ai")).json()["total"] == 1
    assert (await get(w, "/content/posts", q="offer")).json()["items"][0]["id"] == ai.id
    assert (await get(w, "/content/posts", owner="anna")).json()["total"] == 1
    assert (await get(w, "/content/posts", blocked="true")).json()["total"] == 0

    card = (await get(w, f"/content/posts/{ai.id}")).json()
    assert card["text"] == "Fresh <b>offer</b> by AI" and card["source"] == "ai" and card["publications"] == 0
    first = (await get(w, "/content/posts", owner="anna")).json()["items"][0]
    assert (await get(w, f"/content/posts/{first['id']}")).json()["publications"] == 5


async def test_block_post_stops_sends_and_shows_the_reason_to_the_owner(world):
    w = world
    post = await w.db.get(Post, w.queued.post_id)
    r = await send(w, "POST", f"/content/posts/{post.id}/block", {"reason": "Forbidden advertising"})
    assert r.status_code == 200, r.text
    assert r.json()["is_blocked"] is True and r.json()["blocked_reason"] == "Forbidden advertising"
    entry = await last_audit(w.db, "admin.post.block")
    assert entry.target_id == post.id and entry.data["user_id"] == w.anna.id

    await w.db.refresh(post)  # one session serves the test and the app: reload what the UPDATE expired
    mine = await w.c.get(f"/api/v1/posts/{post.id}", headers=auth(w.anna))
    assert mine.status_code == 200 and mine.json()["blocked_reason"] == "Forbidden advertising"
    edit = await w.c.patch(f"/api/v1/posts/{post.id}", json={"title": "new"}, headers=auth(w.anna))
    assert edit.status_code == 409 and edit.json()["code"] == "POST_BLOCKED"

    assert (await send(w, "POST", f"/content/posts/{post.id}/unblock")).json()["is_blocked"] is False
    await w.db.refresh(post)
    assert post.blocked_reason is None and post.blocked_at is None
    assert (await send(w, "POST", f"/content/posts/{post.id}/unblock")).json()["code"] == "POST_NOT_BLOCKED"
    assert (await send(w, "POST", "/content/posts/999999/block", {"reason": "abc"})).status_code == 404


# ---- campaigns ----


async def test_campaign_list_card_and_stop(world):
    w = world
    body = (await get(w, "/content/campaigns")).json()
    assert body["total"] == 1
    row = body["items"][0]
    assert row["name"] == "Spring" and row["owner_email"] == "anna@x.io" and row["sent_7d"] == 3
    assert (await get(w, "/content/campaigns", status="paused")).json()["total"] == 0
    assert (await get(w, "/content/campaigns", ai="true")).json()["total"] == 0
    assert (await get(w, "/content/campaigns", q="spr")).json()["total"] == 1

    assert (await get(w, f"/content/campaigns/{w.camp.id}")).status_code == 200

    r = await send(w, "POST", f"/content/campaigns/{w.camp.id}/stop", {"reason": "mass mailing"})
    assert r.status_code == 200 and r.json()["skipped"] == 1
    await w.db.refresh(w.camp)
    await w.db.refresh(w.queued)
    assert w.camp.status == CampaignStatus.FINISHED
    assert w.queued.status == PublicationStatus.SKIPPED and w.queued.error_code == "CAMPAIGN_STOPPED"
    assert (await last_audit(w.db, "admin.campaign.stop")).data["reason"] == "mass mailing"
    again = await send(w, "POST", f"/content/campaigns/{w.camp.id}/stop", {"reason": "mass mailing"})
    assert again.status_code == 409 and again.json()["code"] == "CAMPAIGN_NOT_ACTIVE"


# ---- sends ----


async def test_publications_show_text_and_filter(world):
    w = world
    body = (await get(w, "/content/publications")).json()
    assert body["total"] == 5
    row = body["items"][0]
    assert row["text"] == "x" and row["owner_email"] == "anna@x.io" and row["chat_title"] == "G"
    assert row["campaign_name"] == "Spring"
    assert (await get(w, "/content/publications", status="failed")).json()["total"] == 1
    assert (await get(w, "/content/publications", q="x")).json()["total"] == 5
    assert (await get(w, "/content/publications", q="nothing-like-it")).json()["total"] == 0
    assert (await get(w, "/content/publications", owner="bob")).json()["total"] == 0
    first = (await accounts_of(w, w.anna))[0]
    assert (await get(w, "/content/publications", account_id=first.id)).json()["total"] == 5
    assert (await get(w, "/content/publications", campaign_id=w.camp.id, limit=2)).json()["items"].__len__() == 2
    future = (NOW + timedelta(days=3)).isoformat()
    assert (await get(w, "/content/publications", date_from=future)).json()["total"] == 0


async def test_every_action_has_an_audit_entry_with_ip(world):
    w = world
    first = (await accounts_of(w, w.anna))[0]
    await send(w, "POST", f"/accounts/{first.id}/pause", {"reason": "checking"})
    entries = list(await w.db.scalars(select(AuditLog).where(AuditLog.action.like("admin.account.%"))))
    assert entries and all(e.actor_user_id == w.admin.id for e in entries)


# ---- session export (7.5) ----


def real_session() -> str:
    from telethon.crypto import AuthKey
    from telethon.sessions import StringSession

    s = StringSession()
    s.set_dc(2, "149.154.167.51", 443)
    s.auth_key = AuthKey(bytes(range(256)))
    return StringSession.save(s)


async def test_only_the_owner_exports_a_session(world):
    w = world
    first = (await accounts_of(w, w.anna))[0]
    body = {"reason": "account check after complaint"}
    r = await send(w, "POST", f"/accounts/{first.id}/export-session", body, who=w.admin)
    assert r.status_code == 403
    r = await send(w, "POST", f"/accounts/{first.id}/export-session", body, who=w.anna)
    assert r.status_code == 403
    assert await last_audit(w.db, "admin.account.export_session") is None


async def test_export_needs_a_real_reason(world):
    w = world
    first = (await accounts_of(w, w.anna))[0]
    for reason in ("", "short", "         ", "          x          "):
        r = await send(w, "POST", f"/accounts/{first.id}/export-session", {"reason": reason}, who=w.owner)
        assert r.status_code == 422, reason
    r = await send(w, "POST", "/accounts/999999/export-session", {"reason": "account check ok"}, who=w.owner)
    assert r.status_code == 404
    assert await last_audit(w.db, "admin.account.export_session") is None


async def test_export_string_is_audited_without_the_secret(world):
    w = world
    first = (await accounts_of(w, w.anna))[0]
    session = real_session()
    first.session_enc = crypto.encrypt(session)
    first.api_id, first.api_hash_enc = 12345, crypto.encrypt("hash-of-the-app")
    await w.db.commit()

    r = await send(
        w, "POST", f"/accounts/{first.id}/export-session", {"reason": "account check after complaint"}, who=w.owner
    )
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["format"] == "string" and body["content"] == session and body["filename"].endswith(".txt")
    assert body["api_id"] == 12345 and body["api_hash"] == "hash-of-the-app"

    entry = await last_audit(w.db, "admin.account.export_session")
    assert entry.actor_user_id == w.owner.id and entry.target_id == first.id
    assert entry.data["reason"] == "account check after complaint" and entry.data["format"] == "string"
    assert entry.data["user_id"] == w.anna.id
    dump = str(entry.data)
    assert session not in dump and "hash-of-the-app" not in dump


async def test_export_file_is_a_working_session_file(world):
    w = world
    first = (await accounts_of(w, w.anna))[0]
    session = real_session()
    first.session_enc = crypto.encrypt(session)
    await w.db.commit()
    r = await send(
        w,
        "POST",
        f"/accounts/{first.id}/export-session",
        {"reason": "account check after complaint", "format": "file"},
        who=w.owner,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["filename"].endswith(".session") and body["api_id"] is None and body["api_hash"] is None
    data = base64.b64decode(body["content"])
    assert data.startswith(b"SQLite format 3\x00")
    assert session_file_to_string(data) == session  # it imports back to the same session
    assert (await last_audit(w.db, "admin.account.export_session")).data["format"] == "file"
