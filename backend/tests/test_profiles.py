import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from telethon import errors as tg_errors
from telethon.tl import types as tl
from telethon.tl.functions.account import UpdateProfileRequest, UpdateUsernameRequest
from telethon.tl.functions.photos import DeletePhotosRequest, GetUserPhotosRequest, UploadProfilePhotoRequest
from telethon.tl.functions.users import GetFullUserRequest

from app.models import MediaFile, ProfileItem, TgAccount, User
from app.models.enums import AccountStatus, ProfileBatchStatus, ProfileItemStatus
from app.services.telegram import profiles

NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)


def test_render_and_problems() -> None:
    assert profiles.render("Support {brand} #{n}", {"brand": "Acme", "n": 3}) == "Support Acme #3"
    assert profiles.render("{brand} {city}", {"brand": "Acme"}) == "Acme {city}"  # unknown stays visible
    account = TgAccount(id=1, is_premium=False)
    ok = ProfileItem(first_name="Anna", bio="x" * 70, username="anna_shop")
    assert profiles.problems(ok, account) == []
    bad = ProfileItem(first_name=" ", bio="x" * 71, username="1bad", last_name="{city}")
    issues = profiles.problems(bad, account)
    assert len(issues) == 4  # empty first name, long bio, bad username, unfilled variable
    assert profiles.problems(ProfileItem(bio="x" * 140), TgAccount(is_premium=True)) == []  # Premium: longer bio


async def seed(db, accounts=2):
    user = User(email="p@x.io")
    db.add(user)
    await db.flush()
    accs = [TgAccount(user_id=user.id, tg_user_id=100 + i, session_enc="x", status=AccountStatus.ACTIVE,
                      first_name=f"Old{i}", username=f"old_{i}") for i in range(accounts)]  # fmt: skip
    db.add_all(accs)
    await db.commit()
    return user, accs


async def test_draft_from_templates_edit_and_start(db, monkeypatch) -> None:
    monkeypatch.setattr(profiles.get_settings(), "profile_change_interval", 45)
    user, (a, b) = await seed(db)
    templates = {"first_name": "{brand} #{n}", "bio": "Hi from {city}"}
    batch = await profiles.create_batch(db, user.id, [a.id, b.id], templates=templates,
                                        variables={"brand": "Acme", "city": "Kyiv"})  # fmt: skip
    assert [(i.first_name, i.bio, i.username) for i in batch.items] == [("Acme #1", "Hi from Kyiv", None),
                                                                        ("Acme #2", "Hi from Kyiv", None)]  # fmt: skip
    with pytest.raises(profiles.ProfileError):
        await profiles.create_batch(db, user.id + 1, [a.id])  # another user's accounts
    await profiles.set_value(db, batch, batch.items[1].id, "bio", "x" * 80)
    with pytest.raises(profiles.ProfileError) as err:
        await profiles.start_batch(db, batch, NOW)
    assert "bio is longer than 70" in str(err.value)
    await profiles.set_value(db, batch, batch.items[1].id, "bio", None)  # keep the current bio
    await profiles.start_batch(db, batch, NOW)
    assert batch.status == ProfileBatchStatus.APPLYING
    assert [i.scheduled_at - NOW for i in batch.items] == [timedelta(0), timedelta(seconds=45)]  # paced
    with pytest.raises(profiles.ProfileError):
        await profiles.set_value(db, batch, batch.items[0].id, "bio", "late")  # not a draft anymore


async def test_assign_avatars_round_robin(db) -> None:
    user, (a, b) = await seed(db)
    photos = [MediaFile(user_id=user.id, kind="photo", filename=f"{i}.jpg", mime_type="image/jpeg", size=1,
                        sha256=str(i), storage_key=f"k{i}") for i in range(2)]  # fmt: skip
    video = MediaFile(user_id=user.id, kind="video", filename="v.mp4", mime_type="video/mp4", size=1, sha256="v",
                      storage_key="kv")  # fmt: skip
    db.add_all([*photos, video])
    await db.flush()
    batch = await profiles.create_batch(db, user.id, [a.id, b.id])
    await profiles.assign_avatars(db, batch, [photos[0].id])
    assert [i.avatar_media_id for i in batch.items] == [photos[0].id, photos[0].id]
    with pytest.raises(profiles.ProfileError):
        await profiles.assign_avatars(db, batch, [video.id])


class FakeTg:
    def __init__(self, errors=None):
        self.errors = errors or {}
        self.requests = []
        self.uploaded = []

    async def get_me(self):
        return SimpleNamespace(first_name="Old0", last_name=None, username="old_0")

    async def upload_file(self, path):
        self.uploaded.append(path)
        return "uploaded"

    async def __call__(self, request):
        self.requests.append(request)
        error = self.errors.get(type(request))
        if error:
            raise error
        if isinstance(request, GetFullUserRequest):
            return SimpleNamespace(full_user=SimpleNamespace(about="old bio"))
        if isinstance(request, UploadProfilePhotoRequest):
            return SimpleNamespace(photo=SimpleNamespace(id=777))
        if isinstance(request, GetUserPhotosRequest):
            return SimpleNamespace(photos=[tl.Photo(id=777, access_hash=1, file_reference=b"r", date=NOW, sizes=[],
                                                    dc_id=1)])  # fmt: skip
        return True

    def sent(self, type_):
        return [r for r in self.requests if isinstance(r, type_)]


async def started(db, user, accounts, **values):
    batch = await profiles.create_batch(db, user.id, [a.id for a in accounts])
    for item in batch.items:
        for key, value in values.items():
            setattr(item, key, value)
    await profiles.start_batch(db, batch, NOW)
    await db.commit()
    return batch


async def test_apply_snapshot_username_warning_avatar_and_rollback(db, monkeypatch, tmp_path) -> None:
    user, (a,) = await seed(db, accounts=1)
    photo = MediaFile(user_id=user.id, kind="photo", filename="a.jpg", mime_type="image/jpeg", size=1, sha256="a",
                      storage_key="a")  # fmt: skip
    db.add(photo)
    await db.flush()
    monkeypatch.setattr(profiles, "path_for", lambda media: tmp_path / "a.jpg")
    batch = await started(db, user, [a], first_name="Anna", bio="Coffee lover", username="anna_taken",
                          avatar_media_id=photo.id)  # fmt: skip
    tg = FakeTg(errors={UpdateUsernameRequest: tg_errors.UsernameOccupiedError(None)})
    result = await profiles.apply_item(db, batch.items[0].id, tg)
    item = batch.items[0]
    assert result == "done USERNAME_OCCUPIED"  # the name, bio and avatar are still applied
    profile = tg.sent(UpdateProfileRequest)[0]
    assert (profile.first_name, profile.last_name, profile.about) == ("Anna", None, "Coffee lover")
    assert (item.old_first_name, item.old_bio, item.old_username, item.new_photo_id) == (
        "Old0",
        "old bio",
        "old_0",
        777,
    )
    assert a.first_name == "Anna" and a.username == "old_0" and batch.status == ProfileBatchStatus.DONE

    revert = await profiles.rollback_batch(db, batch, NOW)
    await db.commit()
    (back,) = revert.items
    assert (back.first_name, back.bio, back.username, back.remove_photo_id) == ("Old0", "old bio", "old_0", 777)
    assert back.last_name is None  # not changed by the batch -> not touched by the rollback
    tg2 = FakeTg()
    assert await profiles.apply_item(db, back.id, tg2) == "done"
    assert tg2.sent(DeletePhotosRequest)[0].id[0].id == 777  # the uploaded avatar is removed


async def test_apply_flood_wait_and_errors(db) -> None:
    user, (a,) = await seed(db, accounts=1)
    batch = await started(db, user, [a], first_name="Anna")
    item_id = batch.items[0].id
    tg = FakeTg(errors={UpdateProfileRequest: tg_errors.FloodWaitError(None, capture=120)})
    assert await profiles.apply_item(db, item_id, tg) == "deferred 120 s"
    item = await db.get(ProfileItem, item_id)
    assert item.status == ProfileItemStatus.PENDING and item.scheduled_at > datetime.now(UTC) + timedelta(seconds=120)
    tg = FakeTg(errors={UpdateProfileRequest: tg_errors.FirstNameInvalidError(None)})
    assert await profiles.apply_item(db, item_id, tg) == "failed FirstNameInvalidError"
    assert batch.status == ProfileBatchStatus.DONE


async def test_ai_fill(db) -> None:
    from app.services.ai.profiles import ai_fill
    from tests.test_ai_generator import fake_client

    user, (a, b) = await seed(db)
    batch = await profiles.create_batch(db, user.id, [a.id, b.id])
    body = {"profiles": [
        {"first_name": "Оля", "last_name": "Бариста", "bio": "Варю каву " * 12, "username": "@olya_coffee"},
        {"first_name": "Максим", "last_name": "", "bio": "Менеджер кав'ярні", "username": "max_cafe"},
    ]}  # fmt: skip
    client = fake_client(text=json.dumps(body))
    await ai_fill(db, batch, "Кав'ярня біля університету, дружній тон", with_username=True, client=client)
    first, second = batch.items
    assert first.first_name == "Оля" and len(first.bio) <= 70 and first.username == "olya_coffee"
    assert second.last_name == "" and second.bio == "Менеджер кав'ярні"
    assert "Bio length limit: 70" in client.messages.calls[0]["messages"][0]["content"]
    assert all(profiles.problems(i, a) == [] for i in batch.items)
