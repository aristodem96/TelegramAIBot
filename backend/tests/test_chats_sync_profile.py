"""The periodic chats sync refreshes the profile as the "Refresh" button does (name, @username, Premium, country)."""

from telethon.tl import types as tl

from app.core import crypto
from app.models import TgAccount, User
from app.services.telegram import chats


class Client:
    async def is_user_authorized(self) -> bool:
        return True

    async def get_me(self):
        return tl.User(id=77, first_name="New name", username="new_user", premium=True, phone="380501234567")


async def test_sync_updates_the_profile(db, monkeypatch) -> None:
    async def nothing(*args, **kwargs):
        return []

    async def no_place(client):
        return None

    monkeypatch.setattr(chats, "fetch_groups", nothing)
    monkeypatch.setattr(chats, "fetch_folders", nothing)
    monkeypatch.setattr(chats, "fetch_login_place", no_place)
    user = User(email="sync@x.io", password_hash="x")
    db.add(user)
    await db.flush()
    account = TgAccount(user_id=user.id, tg_user_id=77, first_name="Old name", username="old_user",
                        session_enc=crypto.encrypt("S"), is_premium=False)  # fmt: skip
    db.add(account)
    await db.commit()

    await chats.sync_account_chats(db, account, Client())
    await db.refresh(account)
    assert (account.first_name, account.username, account.is_premium) == ("New name", "new_user", True)
    assert account.phone_country == "UA" and account.last_connected_at is not None and account.chats_synced_at
