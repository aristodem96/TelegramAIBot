import pytest
from telethon.extensions import html as tl_html
from telethon.tl import types as tl

from app.services.posting.formatting import (
    FormatError,
    entities_from_tl,
    entities_to_tl,
    has_custom_emoji,
    parse_html,
    to_html,
    utf16_len,
    without_custom_emoji,
)


def test_basic_formatting() -> None:
    p = parse_html("Hello <b>bold</b> and <i>italic</i>")
    assert p.text == "Hello bold and italic"
    assert p.entities == [
        {"type": "bold", "offset": 6, "length": 4},
        {"type": "italic", "offset": 15, "length": 6},
    ]


def test_offsets_are_utf16() -> None:
    p = parse_html("😀 <b>hi</b>")
    assert p.entities[0]["offset"] == 3  # emoji = 2 UTF-16 units + space
    assert utf16_len(p.text) == 5


def test_premium_emoji() -> None:
    p = parse_html('Sale <tg-emoji emoji-id="5368324170671202286">🔥</tg-emoji>!')
    assert p.entities == [{"type": "custom_emoji", "offset": 5, "length": 2, "document_id": 5368324170671202286}]
    assert has_custom_emoji(p.entities)
    assert without_custom_emoji(p.entities) == []
    assert p.text == "Sale 🔥!"


def test_link_spoiler_quote_pre_br() -> None:
    p = parse_html(
        '<a href="https://ex.com">site</a><br><span class="tg-spoiler">s</span>'
        '<blockquote expandable>q</blockquote><pre><code class="language-python">x=1</code></pre>'
    )
    assert p.text == "site\nsqx=1"
    types = {e["type"]: e for e in p.entities}
    assert types["text_url"]["url"] == "https://ex.com"
    assert types["spoiler"]["offset"] == 5
    assert types["blockquote"]["collapsed"] is True
    assert types["pre"]["language"] == "python"


def test_entities_and_escaping() -> None:
    p = parse_html("a &lt; b &amp; <b>c</b>")
    assert p.text == "a < b & c"
    assert to_html(p.text, p.entities) == "a &lt; b &amp; <b>c</b>"


def test_whitespace_trimmed_and_offsets_shifted() -> None:
    p = parse_html("  \n<b>x</b>  ")
    assert p.text == "x"
    assert p.entities == [{"type": "bold", "offset": 0, "length": 1}]


@pytest.mark.parametrize(
    ("source", "fragment"),
    [
        ("<b>x", "not closed"),
        ("<b><i>x</b></i>", "expected </i>"),
        ("x</b>", "without opening"),
        ("<div>x</div>", "unsupported tag <div>"),
        ("<a>x</a>", "without href"),
        ('<tg-emoji emoji-id="abc">x</tg-emoji>', "numeric emoji-id"),
        ("<span>x</span>", "tg-spoiler"),
    ],
)
def test_errors(source: str, fragment: str) -> None:
    with pytest.raises(FormatError) as exc:
        parse_html(source)
    assert any(fragment in e for e in exc.value.errors)


def test_roundtrip_html() -> None:
    source = (
        '<b>Big <i>sale</i></b> <tg-emoji emoji-id="1">🔥</tg-emoji>\n'
        '<a href="https://x.y/?a=1&amp;b=2">go</a> <tg-spoiler>secret</tg-spoiler>'
    )
    p = parse_html(source)
    again = parse_html(to_html(p.text, p.entities))
    assert again == p


def test_tl_roundtrip_and_auto_types_skipped() -> None:
    p = parse_html('<b>a</b> <tg-emoji emoji-id="7">🔥</tg-emoji> <a href="https://t.me">l</a>')
    tl_entities = entities_to_tl(p.entities)
    assert {type(e) for e in tl_entities} == {
        tl.MessageEntityBold,
        tl.MessageEntityCustomEmoji,
        tl.MessageEntityTextUrl,
    }
    assert entities_from_tl(tl_entities) == p.entities
    assert entities_to_tl([{"type": "hashtag", "offset": 0, "length": 3}]) == []


def test_matches_telethon_for_common_markup() -> None:
    source = "😀 <b>bold <i>both</i></b> <code>c</code>"
    text, tl_entities = tl_html.parse(source)
    p = parse_html(source)
    assert p.text == text
    assert sorted(entities_from_tl(tl_entities), key=lambda e: (e["offset"], -e["length"])) == p.entities
