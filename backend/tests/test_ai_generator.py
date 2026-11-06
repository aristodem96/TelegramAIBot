import json
from types import SimpleNamespace

import pytest

from app.models import User
from app.services.ai.generator import (
    SYSTEM_PROMPT,
    AiError,
    Usage,
    check_variant,
    generate_posts,
    record_usage,
    tokens_used,
)


class FakeMessages:
    def __init__(self, response):
        self.response = response
        self.calls: list[dict] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def fake_client(variants=None, stop_reason="end_turn", text=None):
    body = text if text is not None else json.dumps({"variants": variants or []})
    response = SimpleNamespace(
        content=[SimpleNamespace(type="text", text=body)],
        stop_reason=stop_reason,
        model="claude-haiku-5-5",
        usage=SimpleNamespace(
            input_tokens=100, output_tokens=50, cache_read_input_tokens=10, cache_creation_input_tokens=None
        ),
    )
    return SimpleNamespace(messages=FakeMessages(response))


def test_check_variant_parses_html() -> None:
    v = check_variant("<b>Sale</b> today 🔥\nCome in", with_media=False)
    assert v.ok and v.text == "Sale today 🔥\nCome in" and v.entities[0]["type"] == "bold"


def test_check_variant_reports_format_and_length_errors() -> None:
    assert check_variant("<p>bad</p>", with_media=False).format_errors
    long = check_variant("x" * 1100, with_media=True)
    assert not long.ok and "CAPTION_TOO_LONG" in {i.code for i in long.validation.issues}
    assert check_variant("x" * 1100, with_media=False).ok


async def test_generate_posts_request_and_result() -> None:
    client = fake_client(["<b>One</b>", "Two", "<i>broken", "Four"])
    r = await generate_posts("Coffee shop promo", variants=3, with_media=True, client=client)
    call = client.messages.calls[0]
    assert call["system"][0]["text"] == SYSTEM_PROMPT and call["system"][0]["cache_control"]["type"] == "ephemeral"
    assert "3 different variant" in call["messages"][0]["content"] and "1024" in call["messages"][0]["content"]
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert [v.ok for v in r.variants] == [True, True, False]  # trimmed to 3, third has unclosed tag
    assert r.usage.total == 160 and r.usage.cache_write_tokens == 0


async def test_generate_posts_clamps_variants() -> None:
    client = fake_client(["a"])
    await generate_posts("task", variants=50, client=client)
    assert "5 different variant" in client.messages.calls[0]["messages"][0]["content"]


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"stop_reason": "refusal"}, "AI_REFUSED"),
        ({"stop_reason": "max_tokens"}, "AI_TRUNCATED"),
        ({"text": "not json"}, "AI_BAD_OUTPUT"),
    ],
)
async def test_generate_posts_errors(kwargs, code) -> None:
    with pytest.raises(AiError) as exc:
        await generate_posts("task", client=fake_client(**kwargs))
    assert exc.value.code == code


async def test_generate_posts_rejects_empty_task() -> None:
    with pytest.raises(AiError) as exc:
        await generate_posts("   ", client=fake_client(["a"]))
    assert exc.value.code == "EMPTY_TASK"


async def test_usage_is_recorded_and_summed(db) -> None:
    user = User(email="ai@example.com")
    db.add(user)
    await db.flush()
    await record_usage(db, user.id, "generate", "claude-haiku-5-5", Usage(100, 50, 10, 5))
    await record_usage(db, user.id, "generate", "claude-haiku-5-5", Usage(1, 1, 0, 0))
    await db.commit()
    assert await tokens_used(db, user.id) == 167


# ---- brand context, editing, templates ----


async def test_brand_is_a_second_cached_system_block() -> None:
    from app.services.ai.generator import generate_posts as generate

    client = fake_client(["One"])
    await generate("Promo", variants=1, brand="Coffee shop in Kyiv, students", client=client)
    system = client.messages.calls[0]["system"]
    assert len(system) == 2 and system[0]["text"] == SYSTEM_PROMPT
    assert "Coffee shop in Kyiv" in system[1]["text"] and system[1]["cache_control"]["type"] == "ephemeral"
    client = fake_client(["One"])
    await generate("Promo", variants=1, client=client)
    assert len(client.messages.calls[0]["system"]) == 1  # no brand: the shared cache only


async def test_edit_post_request_and_premium_emoji_guard() -> None:
    from app.services.ai.generator import EDIT_SYSTEM_PROMPT, edit_post

    original = '<b>Sale</b> <tg-emoji emoji-id="111">🔥</tg-emoji> today'
    client = fake_client([
        '<b>Sale</b> today <tg-emoji emoji-id="111">🔥</tg-emoji>',  # kept the original Premium emoji
        'Sale <tg-emoji emoji-id="999">🔥</tg-emoji>',  # invented id
    ])  # fmt: skip
    r = await edit_post(original, "translate", language="English", instruction="more formal", variants=2, client=client)
    call = client.messages.calls[0]
    assert call["system"][0]["text"] == EDIT_SYSTEM_PROMPT
    content = call["messages"][0]["content"]
    assert "Action: translate" in content and "Target language: English" in content and "more formal" in content
    assert content.endswith(original)
    kept, invented = r.variants
    assert kept.ok and kept.entities[-1]["document_id"] == 111  # validated as a Premium post
    assert not invented.ok and "999" in invented.format_errors[0]


async def test_edit_post_input_errors() -> None:
    from app.services.ai.generator import edit_post

    for args, code in (
        (("x", "summarize"), "BAD_ACTION"),
        (("x", "translate"), "NO_LANGUAGE"),
        (("  ", "shorten"), "EMPTY_POST"),
    ):
        with pytest.raises(AiError) as err:
            await edit_post(*args, client=fake_client([]))
        assert err.value.code == code


async def test_templates_crud_and_generation(db) -> None:
    from app.services.ai import templates

    user = User(email="t@x.io")
    db.add(user)
    await db.flush()
    t = await templates.create_template(db, user.id, "Promo", "  Coffee promo  ", brand="Cozy cafe", variants=9)
    assert t.task == "Coffee promo" and t.variants == 5  # capped
    with pytest.raises(AiError):
        await templates.create_template(db, user.id, "x", "   ")
    assert [x.id for x in await templates.list_templates(db, user.id)] == [t.id]
    with pytest.raises(AiError) as err:
        await templates.get_template(db, user.id + 1, t.id)  # another user's template
    assert err.value.code == "TEMPLATE_NOT_FOUND"

    client = fake_client(["One", "Two"])
    result = await templates.generate_from_template(db, t, variants=2, client=client)
    await db.commit()
    assert len(result.variants) == 2 and "Cozy cafe" in client.messages.calls[0]["system"][1]["text"]
    assert await tokens_used(db, user.id) == 160  # recorded for the template's owner
    await templates.delete_template(db, user.id, t.id)
    await db.commit()
    assert await templates.list_templates(db, user.id) == []


# ---- Premium emoji (ADR-014) ----


def test_custom_emoji_of_utf16_offsets() -> None:
    from app.services.ai.emoji import custom_emoji_of

    text = "😀 Sale 🔥 now ⭐"  # 😀 takes 2 UTF-16 units: offsets must count them
    entities = [
        {"type": "bold", "offset": 3, "length": 4},
        {"type": "custom_emoji", "offset": 8, "length": 2, "document_id": 111},
        {"type": "custom_emoji", "offset": 15, "length": 1, "document_id": 222},
    ]
    assert custom_emoji_of(text, entities) == {111: "🔥", 222: "⭐"}


async def test_user_premium_emoji_most_used_first(db) -> None:
    from app.models import Post
    from app.services.ai.emoji import user_premium_emoji

    user = User(email="e@x.io")
    db.add(user)
    await db.flush()
    fire = {"type": "custom_emoji", "offset": 0, "length": 2, "document_id": 111}
    star = {"type": "custom_emoji", "offset": 3, "length": 1, "document_id": 222}
    db.add_all([
        Post(user_id=user.id, text="🔥 ⭐", entities=[fire, star], has_premium_content=True),
        Post(user_id=user.id, text="🔥 ok", entities=[fire], has_premium_content=True),
        Post(user_id=user.id, text="plain", entities=[], has_premium_content=False),
    ])  # fmt: skip
    await db.commit()
    assert list((await user_premium_emoji(db, user.id)).items()) == [(111, "🔥"), (222, "⭐")]


async def test_generation_with_premium_emoji() -> None:
    from app.services.ai.generator import generate_posts as generate

    client = fake_client(['Sale <tg-emoji emoji-id="111">🔥</tg-emoji>', 'Sale <tg-emoji emoji-id="555">🔥</tg-emoji>'])
    r = await generate("Promo", variants=2, premium_emoji={111: "🔥"}, client=client)
    context = client.messages.calls[0]["system"][1]["text"]
    assert '<tg-emoji emoji-id="111">🔥</tg-emoji>' in context
    good, invented = r.variants
    assert good.ok and good.entities[0]["document_id"] == 111
    assert not invented.ok and "555" in invented.format_errors[0]
    plain = await generate("Promo", variants=1, client=fake_client(['Sale <tg-emoji emoji-id="111">🔥</tg-emoji>']))
    assert not plain.variants[0].ok  # without the user's set no custom emoji is accepted
