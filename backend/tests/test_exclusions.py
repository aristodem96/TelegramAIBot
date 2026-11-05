import pytest
from sqlalchemy import select

from app.models import AccountChat, AuditLog, Chat, TgAccount, User
from app.models.enums import ChatType
from app.services.posting.exclusions import (
    ExclusionError,
    exclude_chats,
    exclusion_suggestions,
    include_chats,
)


async def seed(db):
    owner, other = User(email="a@x.io"), User(email="b@x.io")
    db.add_all([owner, other])
    await db.flush()
    acc = TgAccount(user_id=owner.id, tg_user_id=1, session_enc="x")
    g1 = Chat(tg_chat_id=-1001, type=ChatType.SUPERGROUP, title="Noisy")
    g2 = Chat(tg_chat_id=-1002, type=ChatType.SUPERGROUP, title="Fine")
    db.add_all([acc, g1, g2])
    await db.flush()
    db.add_all(
        [
            AccountChat(account_id=acc.id, chat_id=g1.id, consecutive_errors=4),
            AccountChat(account_id=acc.id, chat_id=g2.id, consecutive_errors=1),
        ]
    )
    await db.flush()
    return owner, other, acc, g1, g2


async def test_suggest_exclude_include(db) -> None:
    owner, _, acc, g1, _ = await seed(db)
    suggestions = await exclusion_suggestions(db, owner.id, threshold=3)
    assert [(s.chat_title, s.consecutive_errors) for s in suggestions] == [("Noisy", 4)]

    await exclude_chats(db, owner.id, [(acc.id, g1.id)], reason="errors")
    link = await db.scalar(select(AccountChat).where(AccountChat.chat_id == g1.id))
    assert link.is_excluded and link.excluded_reason == "errors"
    assert await exclusion_suggestions(db, owner.id, threshold=3) == []

    await include_chats(db, owner.id, [(acc.id, g1.id)])
    assert not link.is_excluded and link.consecutive_errors == 0
    actions = [a.action for a in await db.scalars(select(AuditLog).order_by(AuditLog.id))]
    assert actions == ["chat.exclude", "chat.include"]


async def test_cannot_touch_other_users_accounts(db) -> None:
    _, other, acc, g1, _ = await seed(db)
    with pytest.raises(ExclusionError):
        await exclude_chats(db, other.id, [(acc.id, g1.id)])
