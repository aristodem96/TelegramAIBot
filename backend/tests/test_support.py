from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from anthropic.types import Message, TextBlock, Usage
from sqlalchemy import select

from app.api.deps import get_throttle
from app.api.v1.support import get_support_ai, get_support_bot
from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import SupportChat, SupportMessage, User
from app.models.enums import UserRole
from app.services.ai.generator import AiError
from app.services.auth import Throttle
from app.services.support import chat as support
from app.services.support import knowledge

from tests.test_ai_chat import FakeClaude  # isort: skip
from tests.test_auth import FakeCounter  # isort: skip

GUEST = {"X-Support-Key": "k" * 40}
OWNER_CHAT = "777"


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


def answer(text: str) -> Message:
    return Message(
        id="m", type="message", role="assistant", model="claude-haiku-5-5", content=[TextBlock(type="text", text=text)],
        stop_reason="end_turn", stop_sequence=None, usage=Usage(input_tokens=50, output_tokens=10),
    )  # fmt: skip


class FakeBot:
    def __init__(self) -> None:
        self.sent: list[tuple[str, int | None]] = []
        self.reacted: list[int] = []
        self.chat_id = OWNER_CHAT

    async def send(self, text: str, reply_to: int | None = None) -> int | None:
        self.sent.append((text, reply_to))
        return 1000 + len(self.sent)

    async def react(self, message_id: int) -> None:
        self.reacted.append(message_id)


@pytest.fixture
async def world(db):
    owner, user = User(email="owner@x.io", role=UserRole.OWNER), User(email="u@x.io")
    db.add_all([owner, user])
    await db.commit()
    app = create_app()
    claude, bot, counter = FakeClaude(), FakeBot(), FakeCounter()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_throttle] = lambda: Throttle(counter)
    app.dependency_overrides[get_support_ai] = lambda: claude
    app.dependency_overrides[get_support_bot] = lambda: bot
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield SimpleNamespace(c=client, db=db, claude=claude, bot=bot, owner=owner, user=user, counter=counter)


def tg_reply(text: str, to: int, chat: str = OWNER_CHAT, own: int = 5) -> dict:
    return {"update_id": 1, "message": {"message_id": own, "chat": {"id": int(chat)}, "text": text,
                                         "reply_to_message": {"message_id": to}}}  # fmt: skip


async def test_guest_gets_an_ai_answer_with_knowledge_and_plans(world):
    w = world
    w.claude.responses = [answer("Підключіть акаунт у розділі «Акаунти».")]
    r = await w.c.post("/api/v1/support/messages", json={"text": "Як додати акаунт?", "page": "/"}, headers=GUEST)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [m["sender"] for m in body["messages"]] == ["user", "ai"] and body["live"] is False
    request = w.claude.requests[0]
    assert request["model"] == "claude-haiku-5-5"
    assert "<knowledge>" in request["system"][0]["text"] and "cache_control" in request["system"][0]
    assert "<plans>" in request["system"][1]["text"] and "logged in: no" in request["system"][1]["text"]
    assert request["messages"] == [{"role": "user", "content": "Як додати акаунт?"}]
    chat = await w.db.scalar(select(SupportChat))
    assert chat.user_id is None and chat.guest_key_hash == support.guest_hash("k" * 40) and chat.ai_input_tokens == 50
    assert w.bot.sent == []  # the owner is not bothered while the AI answers

    r = await w.c.get("/api/v1/support/chat", params={"after_id": body["messages"][0]["id"]}, headers=GUEST)
    assert [m["sender"] for m in r.json()["messages"]] == ["ai"]
    assert (await w.c.get("/api/v1/support/chat")).json()["code"] == "SUPPORT_NO_VISITOR"


async def test_live_support_round_trip_through_the_bot(world):
    w = world
    r = await w.c.post("/api/v1/support/messages", json={"text": "Жива підтримка"}, headers=auth(w.user))
    body = r.json()
    assert [(m["sender"], m["text"]) for m in body["messages"]] == [("user", "Жива підтримка"), ("system", "live_on")]
    assert body["live"] is True and w.claude.requests == []
    intro, _ = w.bot.sent[0]
    assert "u@x.io" in intro and "Жива підтримка" in intro

    # While live the AI is silent and the visitor's messages go to the owner.
    await w.c.post("/api/v1/support/messages", json={"text": "Не проходить оплата"}, headers=auth(w.user))
    assert "Не проходить оплата" in w.bot.sent[-1][0] and w.claude.requests == []
    forwarded = await w.db.scalar(select(SupportMessage).where(SupportMessage.text == "Не проходить оплата"))
    assert forwarded.tg_message_id == 1002

    # The owner replies to the forwarded message in Telegram.
    result = await support.handle_update(w.db, tg_reply("Перевірив, усе ок", 1002), w.bot, OWNER_CHAT)
    assert result == "replied" and w.bot.reacted == [5]
    r = await w.c.get("/api/v1/support/chat", headers=auth(w.user))
    assert r.json()["messages"][-1]["sender"] == "admin" and r.json()["unread"] == 1
    await w.c.post("/api/v1/support/read", headers=auth(w.user))
    assert (await w.c.get("/api/v1/support/chat", headers=auth(w.user))).json()["unread"] == 0

    # A reply to the first note works too; /close ends live support and the AI answers again.
    assert await support.handle_update(w.db, tg_reply("/close", 1001), w.bot, OWNER_CHAT) == "closed"
    w.claude.responses = [answer("Ось відповідь")]
    r = await w.c.post("/api/v1/support/messages", json={"text": "Ще питання"}, headers=auth(w.user))
    assert [m["sender"] for m in r.json()["messages"]] == ["user", "ai"]


async def test_the_bot_ignores_strangers_and_hints_the_owner(world):
    w = world
    assert await support.handle_update(w.db, tg_reply("hi", 1, chat="999"), w.bot, OWNER_CHAT) == "ignored"
    no_reply = {"update_id": 2, "message": {"message_id": 9, "chat": {"id": int(OWNER_CHAT)}, "text": "hello"}}
    assert await support.handle_update(w.db, no_reply, w.bot, OWNER_CHAT) == "hint"
    assert await support.handle_update(w.db, tg_reply("x", 424242), w.bot, OWNER_CHAT) == "unknown"


async def test_ai_limit_and_ai_failure_offer_live_support(world, monkeypatch):
    w = world
    monkeypatch.setattr(get_settings(), "support_ai_per_day_guest", 1)
    w.claude.responses = [answer("1")]
    await w.c.post("/api/v1/support/messages", json={"text": "перше"}, headers=GUEST)
    r = await w.c.post("/api/v1/support/messages", json={"text": "друге"}, headers=GUEST)
    assert [(m["sender"], m["text"]) for m in r.json()["messages"]] == [("user", "друге"), ("system", "ai_limit")]

    w.claude.responses = [AiError("AI_UNAVAILABLE", "down")]
    r = await w.c.post("/api/v1/support/messages", json={"text": "питання"}, headers={"X-Support-Key": "z" * 40})
    assert [(m["sender"], m["text"]) for m in r.json()["messages"]] == [("user", "питання"), ("system", "ai_error")]


async def test_a_guest_conversation_moves_to_the_user_after_login(world):
    w = world
    w.claude.responses = [answer("ok")]
    await w.c.post("/api/v1/support/messages", json={"text": "питання"}, headers=GUEST)
    r = await w.c.get("/api/v1/support/chat", headers={**GUEST, **auth(w.user)})
    assert len(r.json()["messages"]) == 2
    chat = await w.db.scalar(select(SupportChat))
    assert chat.user_id == w.user.id and chat.guest_key_hash is None


async def test_admin_lists_answers_and_closes(world):
    w = world
    await w.c.post("/api/v1/support/live", json={"language": "ru"}, headers=GUEST)
    assert (await w.c.get("/api/v1/admin/support/chats", headers=auth(w.user))).status_code == 403
    r = await w.c.get("/api/v1/admin/support/chats", headers=auth(w.owner))
    body = r.json()
    assert body["unread_chats"] == 1 and body["items"][0]["live"] and body["items"][0]["guest"]
    chat_id = body["items"][0]["id"]

    r = await w.c.get(f"/api/v1/admin/support/chats/{chat_id}", headers=auth(w.owner))
    assert r.json()["unread"] == 0 and r.json()["language"] == "ru"
    r = await w.c.post(
        f"/api/v1/admin/support/chats/{chat_id}/messages", json={"text": "Здравствуйте"}, headers=auth(w.owner)
    )
    assert r.json()["messages"][-1]["sender"] == "admin"
    r = await w.c.post(f"/api/v1/admin/support/chats/{chat_id}/close", headers=auth(w.owner))
    assert r.json()["live"] is False and r.json()["messages"][-1]["text"] == "live_off"
    assert (await w.c.get("/api/v1/support/chat", headers=GUEST)).json()["unread"] == 2


def test_live_words():
    for text in ("Жива підтримка", "живая поддержка", "Live support", "з людиною", "оператор!"):
        assert support.wants_live(text), text
    assert not support.wants_live("Як працює автопостинг у групи?")
    assert not support.wants_live("оператор " + "x" * 80)


def test_knowledge_copy_is_up_to_date():
    folder = Path(__file__).parents[2] / "frontend/src/i18n/locales"
    if not folder.exists():
        pytest.skip("no frontend next to the backend")
    assert knowledge.FILE.read_text(encoding="utf-8") == knowledge.build_from(folder), (
        "run: python -m app.services.support.knowledge ../frontend/src/i18n/locales"
    )
