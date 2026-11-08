import copy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import anthropic
import httpx
import pytest
from anthropic.types import Message, TextBlock, ThinkingBlock, ToolUseBlock, Usage
from sqlalchemy import select

from app.api.deps import get_throttle
from app.api.v1.ai_chat import get_ai_client
from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.session import get_db
from app.main import create_app
from app.models import AccountChat, AiChat, AiUsage, Campaign, Chat, Post, TgAccount, User
from app.models.enums import ChatType
from app.services.ai.campaign_chat import delete_old_chats
from app.services.auth import Throttle

from tests.test_auth import FakeCounter  # isort: skip


def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


def message(*blocks, stop="end_turn") -> Message:
    return Message(
        id="msg_1", type="message", role="assistant", model="claude-haiku-5-5", content=list(blocks),
        stop_reason=stop, stop_sequence=None, usage=Usage(input_tokens=100, output_tokens=20),
    )  # fmt: skip


def text(t: str) -> TextBlock:
    return TextBlock(type="text", text=t)


def call(tool: str, i: str, /, **args) -> ToolUseBlock:
    return ToolUseBlock(type="tool_use", id=i, name=tool, input=args)


class FakeClaude:
    """Answers with the scripted responses in order and keeps what each request sent."""

    def __init__(self, *responses) -> None:
        self.responses = list(responses)
        self.requests: list[dict] = []
        self.messages = SimpleNamespace(create=self.create)

    async def create(self, **kwargs):
        self.requests.append(copy.deepcopy(kwargs))
        answer = self.responses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
async def world(db):
    a, b = User(email="a@x.io", timezone="Europe/Kyiv"), User(email="b@x.io")
    db.add_all([a, b])
    await db.flush()
    alice = TgAccount(user_id=a.id, tg_user_id=1, session_enc="x", first_name="Alice", phone="+380501112233")
    cars = Chat(tg_chat_id=-1001, type=ChatType.SUPERGROUP, title="Auto Kyiv", username="autokyiv")
    pets = Chat(tg_chat_id=-1002, type=ChatType.SUPERGROUP, title="Pets")
    post = Post(user_id=a.id, text="Sale!", title="Sale")
    db.add_all([alice, cars, pets, post])
    await db.flush()
    db.add_all([AccountChat(account_id=alice.id, chat_id=c.id, rights={"send_text": True}) for c in (cars, pets)])
    await db.commit()

    app = create_app()
    claude = FakeClaude()

    async def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_throttle] = lambda: Throttle(FakeCounter())
    app.dependency_overrides[get_ai_client] = lambda: claude
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield SimpleNamespace(c=client, db=db, claude=claude, a=a, b=b, alice=alice, cars=cars, pets=pets, post=post)


async def test_the_ai_looks_things_up_and_saves_a_draft(world):
    w = world
    thinking = ThinkingBlock(type="thinking", thinking="", signature="sig-1")
    w.claude.responses = [
        message(thinking, call("list_accounts", "t1"), call("find_chats", "t2", keywords=["auto"]), stop="tool_use"),
        message(
            call(
                "save_campaign", "t3", name="Cars", account_ids=[w.alice.id], chat_ids=[w.cars.id], post_ids=[w.post.id]
            ),
            stop="tool_use",
        ),  # fmt: skip
        message(text("Готово: чернетка «Cars» — 1 акаунт, 1 група, пост «Sale». Запустити?")),
    ]
    r = await w.c.post("/api/v1/ai/chats", json={"text": "Пост Sale у групи про авто з Alice"}, headers=auth(w.a))
    assert r.status_code == 201, r.text
    body = r.json()
    assert [i["kind"] for i in body["items"]] == ["user", "campaign", "assistant"]
    campaign = await w.db.scalar(select(Campaign).where(Campaign.user_id == w.a.id))
    assert campaign.status.value == "draft" and campaign.name == "Cars" and campaign.timezone == "Europe/Kyiv"
    assert body["campaign_ids"] == [campaign.id] and body["items"][1]["campaign_id"] == campaign.id

    first, second, third = w.claude.requests
    assert first["model"] == "claude-haiku-5-5" and "temperature" not in first
    context, said = first["messages"][0]["content"]
    assert "Europe/Kyiv" in context["text"] and said["text"] == "Пост Sale у групи про авто з Alice"
    assert second["messages"][1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig-1"}
    results = second["messages"][2]["content"]
    assert [r["tool_use_id"] for r in results] == ["t1", "t2"] and not any(r.get("is_error") for r in results)
    assert "+380" not in str(results)  # phones never reach the AI
    assert "Auto Kyiv" in results[1]["content"] and "Pets" not in results[1]["content"]
    assert third["messages"][: len(second["messages"])] == second["messages"]  # append-only history
    assert first["system"] == third["system"] and first["tools"] == third["tools"]

    usage = list(await w.db.scalars(select(AiUsage).where(AiUsage.user_id == w.a.id)))
    assert [(u.kind, u.input_tokens) for u in usage] == [("campaign_chat", 300)]  # one quota unit per message


async def test_start_needs_a_confirmation_in_a_later_message(world):
    w = world
    save = call("save_campaign", "s", name="Cars", account_ids=[w.alice.id], chat_ids=[w.cars.id],
                post_ids=[w.post.id])  # fmt: skip
    w.claude.responses = [message(save, stop="tool_use"), message(text("Чернетка готова"))]
    chat = (await w.c.post("/api/v1/ai/chats", json={"text": "кампанія"}, headers=auth(w.a))).json()
    campaign = await w.db.scalar(select(Campaign))
    url = f"/api/v1/ai/chats/{chat['id']}/messages"

    # Asking and starting in the same message is refused.
    w.claude.responses = [
        message(
            call("request_start", "q", campaign_id=campaign.id),
            call("start_campaign", "x", campaign_id=campaign.id),
            stop="tool_use",
        ),
        message(text("Ви точно впевнені?")),
    ]  # fmt: skip
    r = await w.c.post(url, json={"text": "запускай"}, headers=auth(w.a))
    assert r.status_code == 200, r.text
    refused = w.claude.requests[-1]["messages"][-1]["content"][1]
    assert refused["is_error"] and "Not confirmed" in refused["content"]
    assert r.json()["pending_start_campaign_id"] == campaign.id
    assert [i["kind"] for i in r.json()["items"]][-2:] == ["confirm_start", "assistant"]
    await w.db.refresh(campaign)
    assert campaign.status.value == "draft"

    # The user's next message confirms.
    w.claude.responses = [
        message(call("start_campaign", "y", campaign_id=campaign.id), stop="tool_use"),
        message(text("Запущено")),
    ]
    r = await w.c.post(url, json={"text": "так"}, headers=auth(w.a))
    assert r.status_code == 200, r.text
    await w.db.refresh(campaign)
    assert campaign.status.value == "active"
    assert r.json()["items"][-2]["kind"] == "started" and r.json()["pending_start_campaign_id"] is None


async def test_a_failed_ai_request_leaves_nothing_behind(world):
    w = world
    down = anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    w.claude.responses = [
        message(call("save_campaign", "s", name="Half", account_ids=[w.alice.id]), stop="tool_use"),
        down,
    ]
    r = await w.c.post("/api/v1/ai/chats", json={"text": "hi"}, headers=auth(w.a))
    assert r.status_code == 400 and r.json()["code"] == "AI_UNAVAILABLE"
    assert await w.db.scalar(select(Campaign)) is None and await w.db.scalar(select(AiChat)) is None
    assert await w.db.scalar(select(AiUsage)) is None


async def test_tool_errors_go_back_to_the_ai(world):
    w = world
    w.claude.responses = [
        message(call("save_campaign", "s", account_ids=[w.alice.id]), call("find_chats", "f", kind="planets"),
                call("nope", "n"), stop="tool_use"),
        message(text("Як назвати кампанію?")),
    ]  # fmt: skip
    r = await w.c.post("/api/v1/ai/chats", json={"text": "hi"}, headers=auth(w.a))
    assert r.status_code == 201
    results = w.claude.requests[1]["messages"][-1]["content"]
    assert all(r["is_error"] for r in results[:1]) and "needs a name" in results[0]["content"]
    assert results[2]["is_error"] and "Unknown tool" in results[2]["content"]


async def test_the_last_step_must_answer_in_words(world, monkeypatch):
    w = world
    monkeypatch.setattr(get_settings(), "ai_chat_tool_rounds", 2)
    w.claude.responses = [message(call("list_accounts", "a"), stop="tool_use"), message(text("Ось ваші акаунти"))]
    r = await w.c.post("/api/v1/ai/chats", json={"text": "hi"}, headers=auth(w.a))
    assert r.status_code == 201
    assert "tool_choice" not in w.claude.requests[0] and w.claude.requests[1]["tool_choice"] == {"type": "none"}


async def test_chats_are_private_limited_and_expire(world, monkeypatch):
    w = world
    w.claude.responses = [message(text("Привіт"))]
    chat = (await w.c.post("/api/v1/ai/chats", json={"text": "hi"}, headers=auth(w.a))).json()
    assert (await w.c.get(f"/api/v1/ai/chats/{chat['id']}", headers=auth(w.b))).status_code == 404
    assert (
        await w.c.post(f"/api/v1/ai/chats/{chat['id']}/messages", json={"text": "x"}, headers=auth(w.b))
    ).status_code == 404
    assert [c["id"] for c in (await w.c.get("/api/v1/ai/chats", headers=auth(w.a))).json()] == [chat["id"]]

    monkeypatch.setattr(get_settings(), "ai_chat_max_turns", 1)
    r = await w.c.post(f"/api/v1/ai/chats/{chat['id']}/messages", json={"text": "x"}, headers=auth(w.a))
    assert r.status_code == 409 and r.json()["code"] == "AI_CHAT_TOO_LONG"

    assert await delete_old_chats(w.db, datetime.now(UTC) + timedelta(days=29)) == 0
    assert await delete_old_chats(w.db, datetime.now(UTC) + timedelta(days=31)) == 1
