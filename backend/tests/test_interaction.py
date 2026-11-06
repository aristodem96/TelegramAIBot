import json
import random
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from telethon.tl import types as tl
from telethon.tl.functions.contacts import ImportContactsRequest, ResolveUsernameRequest
from telethon.tl.functions.messages import GetHistoryRequest, ReadHistoryRequest, SetTypingRequest

from app.models import AiUsage, InteractionMessage, InteractionPair, TgAccount, User
from app.models.enums import AccountStatus, InteractionPairStatus
from app.services.ai.generator import AiError
from app.services.interaction import service
from app.services.interaction.ai import DIALOG_SYSTEM, Turn, compose_line, generate_persona, persona_text
from app.services.interaction.messaging import PeerNotFound, find_partner, read_dialog, send_typed, typing_seconds

NOW = datetime.now(UTC)
PERSONA = {"language": "es", "style": "relaxed", "interests": ["football", "coffee"], "message_length": "short",
           "emoji": "rarely", "quirks": "no capital letters"}  # fmt: skip


class FakeMessages:
    def __init__(self, bodies):
        self.bodies = list(bodies)
        self.calls: list[dict] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        body = self.bodies.pop(0)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps(body))],
            stop_reason="end_turn",
            model="claude-haiku-5-5",
            usage=SimpleNamespace(
                input_tokens=200, output_tokens=30, cache_read_input_tokens=0, cache_creation_input_tokens=0
            ),  # fmt: skip
        )


def ai(*bodies):
    return SimpleNamespace(messages=FakeMessages(bodies))


async def no_sleep(seconds):
    pass


# ---- AI ----


async def test_persona_keeps_account_language() -> None:
    client = ai(PERSONA | {"language": "en"})
    persona, usage, _ = await generate_persona(name="Ana", language="es", hint="student", client=client)
    assert persona["language"] == "es" and usage.total == 230
    request = client.messages.calls[0]["messages"][0]["content"]
    assert "Language: es" in request and "student" in request


async def test_compose_line_request_and_validation() -> None:
    client = ai({"message": "hola! que tal el finde?", "end_dialog": False})
    history = [Turn(False, "hey"), Turn(True, "hi")]
    line = await compose_line(persona=PERSONA, name="Ana", partner_name="Luis", topic="weekend plans",
                              summary="music", history=history, client=client)  # fmt: skip
    call = client.messages.calls[0]
    assert call["system"][0]["text"] == DIALOG_SYSTEM and call["system"][0]["cache_control"]["type"] == "ephemeral"
    content = call["messages"][0]["content"]
    assert "Them: hey\nYou: hi" in content and "weekend plans" in content and "music" in content
    assert line.text == "hola! que tal el finde?" and not line.end_dialog

    with pytest.raises(AiError) as err:
        await compose_line(persona=None, name=None, partner_name=None, topic="t", summary=None, history=[],
                           client=ai({"message": "  ", "end_dialog": False}))  # fmt: skip
    assert err.value.code == "AI_EMPTY"
    with pytest.raises(AiError) as err:
        await compose_line(persona=None, name=None, partner_name=None, topic="t", summary=None, history=[],
                           client=ai({"message": "x" * 500, "end_dialog": False}))  # fmt: skip
    assert err.value.code == "AI_TOO_LONG"


def test_persona_text() -> None:
    text = persona_text(PERSONA, "Ana")
    assert "Name: Ana" in text and "Interests: football, coffee" in text and "Quirks: no capital letters" in text


# ---- Telegram ----


class FakeTg:
    def __init__(self, users=(), resolved=None, history=()):
        self.users = list(users)
        self.resolved = resolved
        self.history = list(history)
        self.requests: list = []
        self.sent: list = []

    async def __call__(self, request):
        self.requests.append(request)
        if isinstance(request, ImportContactsRequest):
            return SimpleNamespace(users=self.users)
        if isinstance(request, ResolveUsernameRequest):
            return self.resolved
        if isinstance(request, GetHistoryRequest):
            return SimpleNamespace(messages=list(reversed(self.history)))
        return True

    async def send_message(self, peer, text):
        self.sent.append((peer, text))
        return SimpleNamespace(id=777)

    def of(self, type_):
        return [r for r in self.requests if isinstance(r, type_)]


def partner(**kw):
    return TgAccount(id=2, tg_user_id=5002, phone="34600000002", first_name="Luis", **kw)


async def test_find_partner_cached_contact_and_username() -> None:
    found = await find_partner(FakeTg(), partner(), cached_hash=99)
    assert found.via == "cached" and found.peer.access_hash == 99

    tg = FakeTg(users=[tl.User(id=5002, access_hash=55)])
    found = await find_partner(tg, partner(), None)
    assert found.via == "contact" and found.peer.access_hash == 55
    assert tg.of(ImportContactsRequest)[0].contacts[0].phone == "34600000002"

    resolved = SimpleNamespace(users=[tl.User(id=5002, access_hash=66)])
    found = await find_partner(FakeTg(resolved=resolved), partner(username="luis"), None)  # phone privacy
    assert found.via == "username" and found.peer.access_hash == 66
    with pytest.raises(PeerNotFound):
        await find_partner(FakeTg(), partner(), None)


async def test_read_dialog_cuts_previous_dialogs() -> None:
    peer = tl.PeerUser(5002)
    history = [
        tl.Message(id=1, peer_id=peer, date=NOW - timedelta(days=2), message="old topic", out=True),
        tl.Message(id=2, peer_id=peer, date=NOW - timedelta(minutes=5), message="hey", out=False),
        tl.Message(id=3, peer_id=peer, date=NOW - timedelta(minutes=4), message="hi!", out=True),
        tl.Message(id=4, peer_id=peer, date=NOW - timedelta(minutes=1), message="how are you", out=False),
    ]
    turns, last_in = await read_dialog(FakeTg(history=history), tl.InputPeerUser(5002, 1), 20,
                                       since=NOW - timedelta(hours=1))  # fmt: skip
    assert [t.text for t in turns] == ["hey", "hi!", "how are you"] and [t.mine for t in turns] == [False, True, False]
    assert last_in == 4


async def test_send_typed_shows_typing_for_text_length() -> None:
    tg = FakeTg()
    slept: list[float] = []

    async def sleep(s):
        slept.append(s)

    message = await send_typed(tg, tl.InputPeerUser(5002, 1), "x" * 60, sleep=sleep, rng=random.Random(1))
    assert message.id == 777 and tg.sent[0][1] == "x" * 60
    assert len(tg.of(SetTypingRequest)) == len(slept) >= 2  # refreshed every few seconds
    assert abs(sum(slept) - typing_seconds("x" * 60, random.Random(1))) < 1e-9
    assert 2.0 <= typing_seconds("ok") and typing_seconds("x" * 5000) == 25.0


# ---- dialog step (database) ----


async def seed(db):
    user = User(email="u@x.io")
    db.add(user)
    await db.flush()
    a = TgAccount(user_id=user.id, tg_user_id=5001, phone="34600000001", first_name="Ana", session_enc="x",
                  status=AccountStatus.ACTIVE, persona=PERSONA, device={"lang_code": "es"})  # fmt: skip
    b = TgAccount(user_id=user.id, tg_user_id=5002, phone="34600000002", first_name="Luis", session_enc="x",
                  status=AccountStatus.ACTIVE, persona=PERSONA)  # fmt: skip
    db.add_all([a, b])
    await db.flush()
    group = await service.create_group(db, user.id, "test", [a.id, b.id])
    await db.commit()
    return user, a, b, group


async def test_dialog_step_sends_and_journals(db) -> None:
    user, a, b, group = await seed(db)
    tg = FakeTg(users=[tl.User(id=5002, access_hash=55)])
    client = ai({"message": "hola luis", "end_dialog": False})
    result = await service.dialog_step(db, group.id, a, b, tg, ai_client=client, sleep=no_sleep, rng=random.Random(2))
    assert result.status == "sent" and result.text == "hola luis" and tg.sent[0][1] == "hola luis"
    pair = await db.get(InteractionPair, result.pair_id)
    assert pair.a_peer_hash == 55 and pair.b_peer_hash is None and not pair.contacts_added
    assert pair.messages_count == 1 and pair.last_sender_id == a.id and pair.topic
    message = (await db.scalars(select(InteractionMessage))).one()
    assert message.tg_message_id == 777 and message.receiver_account_id == b.id
    usage = (await db.scalars(select(AiUsage))).one()
    assert usage.kind == "interaction" and usage.user_id == user.id
    assert not tg.of(ReadHistoryRequest)  # nothing incoming to mark read yet

    # B answers: the cached pair is reused, B finds A, both hashes are known -> mutual contacts
    tg_b = FakeTg(users=[tl.User(id=5001, access_hash=44)])
    answer = ai({"message": "hey!", "end_dialog": True})
    result_b = await service.dialog_step(db, group.id, b, a, tg_b, ai_client=answer, sleep=no_sleep)
    assert result_b.pair_id == pair.id and result_b.status == "ended"
    await db.refresh(pair)
    assert pair.contacts_added and pair.status == InteractionPairStatus.CLOSED and pair.messages_count == 2

    # A new dialog of the same accounts gets a different topic and remembers the previous one
    next_pair = await service.open_pair(db, group.id, a.id, b.id, random.Random(3))
    assert next_pair.id != pair.id and next_pair.topic != pair.topic and next_pair.summary == pair.topic
    assert next_pair.a_peer_hash == 55 and next_pair.b_peer_hash == 44


async def test_dialog_step_without_peer_or_ai(db) -> None:
    _, a, b, group = await seed(db)
    result = await service.dialog_step(db, group.id, a, b, FakeTg(), ai_client=ai(), sleep=no_sleep)
    assert result.status == "no_peer"
    tg = FakeTg(users=[tl.User(id=5002, access_hash=55)])
    failing = SimpleNamespace(messages=SimpleNamespace(create=_refuse))
    result = await service.dialog_step(db, group.id, a, b, tg, ai_client=failing, sleep=no_sleep)
    assert result.status == "ai_error" and result.code == "AI_REFUSED" and not tg.sent
    b.status = AccountStatus.PAUSED
    assert (await service.dialog_step(db, group.id, a, b, tg, sleep=no_sleep)).status == "not_ready"


async def _refuse(**kwargs):
    return SimpleNamespace(content=[], stop_reason="refusal", model="m",
                           usage=SimpleNamespace(input_tokens=1, output_tokens=0))  # fmt: skip


async def test_ensure_persona_generated_once(db) -> None:
    _, a, _, _ = await seed(db)
    a.persona = None
    client = ai(PERSONA | {"language": "en"})
    persona = await service.ensure_persona(db, a, ai_client=client)
    assert persona["language"] == "es"  # from the session's lang_code
    assert await service.ensure_persona(db, a, ai_client=client) is persona and len(client.messages.calls) == 1


async def test_create_group_validates_owner(db) -> None:
    user, a, b, _ = await seed(db)
    with pytest.raises(service.InteractionError):
        await service.create_group(db, user.id + 1, "x", [a.id])


def test_normalize_language() -> None:
    assert service.normalize_language(None) is None and service.normalize_language("account") is None
    assert service.normalize_language("UK") == "uk" and service.normalize_language("es-ES") == "es"
    with pytest.raises(service.InteractionError):
        service.normalize_language("ukrainian!")


async def test_group_language_overrides_persona_language() -> None:
    client = ai({"message": "привіт", "end_dialog": False})
    await compose_line(persona=PERSONA, name="Ana", partner_name="Luis", topic="t", summary=None, history=[],
                       language="uk", client=client)  # fmt: skip
    content = client.messages.calls[0]["messages"][0]["content"]
    assert content.rstrip().endswith("keep the persona's style and habits.") and "Ukrainian (uk)" in content
    assert "Language: es" not in content
    assert "Quirks: no capital letters" in content  # style stays

    client = ai({"message": "hola", "end_dialog": False})
    await compose_line(persona=PERSONA, name="Ana", partner_name="Luis", topic="t", summary=None, history=[],
                       client=client)  # fmt: skip
    content = client.messages.calls[0]["messages"][0]["content"]
    assert "Language: es" in content and "Required language" not in content  # default: account's own


async def test_dialog_step_uses_group_language(db) -> None:
    user, a, b, _ = await seed(db)
    group = await service.create_group(db, user.id, "uk", [a.id, b.id], language="uk")
    await db.commit()
    client = ai({"message": "привіт", "end_dialog": False})
    tg = FakeTg(users=[tl.User(id=5002, access_hash=55)])
    await service.dialog_step(db, group.id, a, b, tg, ai_client=client, sleep=no_sleep)
    assert "Required language: Ukrainian (uk)" in client.messages.calls[0]["messages"][0]["content"]


async def test_language_change_restarts_dialog(db) -> None:
    user, a, b, group = await seed(db)
    first = await service.open_pair(db, group.id, a.id, b.id, random.Random(1))
    assert first.language is None
    assert (await service.open_pair(db, group.id, a.id, b.id, language=None)).id == first.id
    uk = await service.open_pair(db, group.id, a.id, b.id, random.Random(2), language="uk")
    assert uk.id != first.id and uk.language == "uk" and first.status == InteractionPairStatus.CLOSED
    assert first.topic in (uk.summary or "")
