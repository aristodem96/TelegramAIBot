"""The account card shows the profile as Telegram has it: name, bio, how many photos, the small avatar."""

import base64
from types import SimpleNamespace

import httpx
import pytest
from telethon.tl.functions.users import GetFullUserRequest

from app.core import crypto
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import TgAccount, User
from app.services.telegram import account_card

JPEG = b"\xff\xd8\xff\xe0small-photo"


class FakeTg:
    def __init__(self, photos=2, about="Hello, I sell tea", avatar=JPEG, fail=None):
        self.photos, self.about, self.avatar, self.fail = photos, about, avatar, fail

    async def __call__(self, request):
        if self.fail:
            raise self.fail
        assert isinstance(request, GetFullUserRequest)
        return SimpleNamespace(full_user=SimpleNamespace(about=self.about))

    async def get_profile_photos(self, who, limit):
        return _Photos([object()] * min(self.photos, limit), self.photos)

    async def download_profile_photo(self, who, file, download_big):
        assert file is bytes and download_big is False  # the small one only
        return self.avatar

    async def get_me(self):
        return ME


class _Photos(list):
    def __init__(self, items, total):
        super().__init__(items)
        self.total = total


ME = SimpleNamespace(first_name="Anna", last_name="Koval", username="anna")


async def test_the_card_has_name_bio_photo_count_and_the_small_avatar() -> None:
    card = await account_card.read_card(FakeTg(), ME)
    assert (card.last_name, card.bio, card.photo_count, card.avatar) == ("Koval", "Hello, I sell tea", 2, JPEG)


async def test_an_empty_profile_is_empty_not_missing() -> None:
    card = await account_card.read_card(FakeTg(photos=0, about=""), SimpleNamespace(last_name=None))
    assert (card.last_name, card.bio, card.photo_count, card.avatar) == (None, None, 0, None)


async def test_a_photo_that_is_too_big_is_not_stored() -> None:
    card = await account_card.read_card(FakeTg(avatar=b"x" * (account_card.MAX_AVATAR_BYTES + 1)), ME)
    assert card.avatar is None and card.photo_count == 2


async def test_a_failed_read_does_not_break_the_caller_and_leaves_the_card_as_it_was() -> None:
    account = TgAccount(bio="old", photo_count=5)
    assert await account_card.refresh_card(FakeTg(fail=RuntimeError("flood")), account, ME) is False
    assert (account.bio, account.photo_count, account.profile_read_at) == ("old", 5, None)
    assert await account_card.refresh_card(FakeTg(), account, ME) is True
    assert (account.bio, account.photo_count, account.avatar) == ("Hello, I sell tea", 2, JPEG)
    assert account.profile_read_at is not None
    account_card.forget_photos(account)
    assert (account.photo_count, account.avatar) == (0, None)


@pytest.fixture
async def world(db):
    user, other = User(email="o@x.io"), User(email="x@x.io")
    db.add_all([user, other])
    await db.flush()
    anna = TgAccount(user_id=user.id, tg_user_id=1, session_enc=crypto.encrypt("S"), first_name="Anna")
    anna.last_name, anna.bio, anna.photo_count, anna.avatar = "Koval", "Tea", 1, JPEG
    mallory = TgAccount(user_id=other.id, tg_user_id=2, session_enc=crypto.encrypt("S"))
    db.add_all([anna, mallory])
    await db.commit()
    app = create_app()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    headers = {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}
    async with httpx.AsyncClient(transport=transport, base_url="http://t", headers=headers) as client:
        yield SimpleNamespace(c=client, anna=anna, mallory=mallory, db=db)


async def test_the_detail_carries_the_avatar_and_the_list_does_not(world):
    w = world
    detail = (await w.c.get(f"/api/v1/accounts/{w.anna.id}")).json()
    assert detail["avatar"] == "data:image/jpeg;base64," + base64.b64encode(JPEG).decode()
    assert (detail["last_name"], detail["bio"], detail["photo_count"]) == ("Koval", "Tea", 1)
    [listed] = (await w.c.get("/api/v1/accounts")).json()["items"]
    assert "avatar" not in listed and listed["bio"] == "Tea"  # the picture is only in the detail
    assert (await w.c.get(f"/api/v1/accounts/{w.mallory.id}")).status_code == 404


async def test_an_account_not_read_yet_says_so(world):
    w = world
    blank = TgAccount(user_id=w.anna.user_id, tg_user_id=3, session_enc=crypto.encrypt("S"))
    w.db.add(blank)
    await w.db.commit()
    detail = (await w.c.get(f"/api/v1/accounts/{blank.id}")).json()
    assert (detail["avatar"], detail["photo_count"], detail["bio"], detail["profile_read_at"]) == (
        None,
        None,
        None,
        None,
    )
