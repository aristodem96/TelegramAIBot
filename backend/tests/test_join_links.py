import pytest

from app.services.telegram.join_links import JoinLink, LinkError, LinkKind, parse_link

U, INV, C = LinkKind.USERNAME, LinkKind.INVITE, LinkKind.CHATLIST


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("@coffee_chat", JoinLink(U, "coffee_chat")),
        ("coffee_chat", JoinLink(U, "coffee_chat")),
        ("https://t.me/coffee_chat", JoinLink(U, "coffee_chat")),
        ("t.me/coffee_chat/123", JoinLink(U, "coffee_chat")),
        ("https://telegram.me/coffee_chat?start=x", JoinLink(U, "coffee_chat")),
        ("https://t.me/+AbC_d-123", JoinLink(INV, "AbC_d-123")),
        ("https://t.me/joinchat/AbCd1234", JoinLink(INV, "AbCd1234")),
        ("tg://join?invite=AbCd1234", JoinLink(INV, "AbCd1234")),
        ("https://t.me/addlist/Slug_123", JoinLink(C, "Slug_123")),
        ("tg://addlist?slug=Slug_123", JoinLink(C, "Slug_123")),
        ("tg://resolve?domain=coffee_chat", JoinLink(U, "coffee_chat")),
        ("  @coffee_chat  ", JoinLink(U, "coffee_chat")),
    ],
)
def test_parse_link(raw, expected) -> None:
    assert parse_link(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", "@ab", "https://example.com/chat", "https://t.me/", "https://t.me/addlist/", "t.me/share/url", "a b c"],
)
def test_parse_link_errors(raw) -> None:
    with pytest.raises(LinkError):
        parse_link(raw)


def test_link_str_roundtrip() -> None:
    for raw in ("@coffee_chat", "https://t.me/+AbCd1234", "https://t.me/addlist/Slug_123"):
        assert parse_link(str(parse_link(raw))) == parse_link(raw)
