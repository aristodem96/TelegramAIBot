"""Post formatting: strict Telegram-HTML <-> (text, entities) conversion.

Internal entity format (stored in Post.entities as JSON):
    {"type": "bold", "offset": 0, "length": 5}
    {"type": "text_url", "offset": 0, "length": 5, "url": "https://..."}
    {"type": "pre", "offset": 0, "length": 5, "language": "python"}
    {"type": "blockquote", "offset": 0, "length": 5, "collapsed": true}
    {"type": "custom_emoji", "offset": 0, "length": 2, "document_id": 5368324170671202286}
Offsets/lengths are in UTF-16 code units, exactly as Telegram expects.

Supported HTML (Telegram Bot API subset): <b> <strong> <i> <em> <u> <ins> <s> <strike> <del>
<tg-spoiler> <span class="tg-spoiler"> <a href> <code> <pre> <pre><code class="language-x">
<blockquote> <blockquote expandable> <tg-emoji emoji-id> <br>.
Unlike Telethon's lenient parser, unknown/unclosed/mismatched tags are reported as errors.
"""

import html
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

from telethon.helpers import add_surrogate, del_surrogate
from telethon.tl import types as tl

Entity = dict[str, Any]

_SIMPLE_TAGS = {
    "b": "bold",
    "strong": "bold",
    "i": "italic",
    "em": "italic",
    "u": "underline",
    "ins": "underline",
    "s": "strike",
    "strike": "strike",
    "del": "strike",
    "tg-spoiler": "spoiler",
    "code": "code",
    "pre": "pre",
    "blockquote": "blockquote",
}

# Entity types Telegram detects by itself in message text; not sent explicitly.
AUTO_DETECTED = {"url", "email", "mention", "hashtag", "cashtag", "bot_command", "phone", "bank_card"}


class FormatError(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass
class ParsedText:
    text: str
    entities: list[Entity] = field(default_factory=list)


def utf16_len(text: str) -> int:
    return len(add_surrogate(text))


@dataclass
class _Open:
    tag: str
    entity: Entity | None  # None for tags that only wrap (e.g. <code> inside <pre>)
    line: int


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.text = ""  # surrogate-expanded: len() == UTF-16 length
        self.entities: list[Entity] = []
        self.stack: list[_Open] = []
        self.errors: list[str] = []

    def _err(self, msg: str) -> None:
        self.errors.append(f"line {self.getpos()[0]}: {msg}")

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        attrs = dict(attrs_list)
        line = self.getpos()[0]
        if tag == "br":
            self.text += "\n"
            return

        entity: Entity | None
        if tag == "span":
            if attrs.get("class") != "tg-spoiler":
                self._err('<span> is only allowed as <span class="tg-spoiler">')
            entity = {"type": "spoiler"}
        elif tag == "a":
            href = (attrs.get("href") or "").strip()
            if not href:
                self._err("<a> without href")
            entity = {"type": "text_url", "url": href}
        elif tag == "tg-emoji":
            try:
                entity = {"type": "custom_emoji", "document_id": int(attrs.get("emoji-id") or "")}
            except ValueError:
                self._err('<tg-emoji> requires numeric emoji-id="..."')
                entity = None
        elif tag == "code" and self.stack and self.stack[-1].tag == "pre" and self.stack[-1].entity is not None:
            cls = attrs.get("class") or ""
            if cls.startswith("language-"):
                self.stack[-1].entity["language"] = cls.removeprefix("language-")
            entity = None
        elif tag in _SIMPLE_TAGS:
            entity = {"type": _SIMPLE_TAGS[tag]}
            if tag == "pre":
                entity["language"] = ""
            if tag == "blockquote" and "expandable" in attrs:
                entity["collapsed"] = True
        else:
            self._err(f"unsupported tag <{tag}>")
            entity = None

        if entity is not None:
            entity["offset"] = len(self.text)
        self.stack.append(_Open(tag, entity, line))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.text += "\n"
        else:
            self._err(f"self-closing <{tag}/> is not allowed")

    def handle_endtag(self, tag: str) -> None:
        if tag == "br":
            return
        if not self.stack:
            self._err(f"closing </{tag}> without opening tag")
            return
        top = self.stack[-1]
        if top.tag != tag:
            self._err(f"expected </{top.tag}> (opened on line {top.line}), got </{tag}>")
            if not any(o.tag == tag for o in self.stack):
                return
            while self.stack[-1].tag != tag:  # recover: close inner tags
                self.stack.pop()
            top = self.stack[-1]
        self.stack.pop()
        if top.entity is not None:
            top.entity["length"] = len(self.text) - top.entity["offset"]
            self.entities.append(top.entity)

    def handle_data(self, data: str) -> None:
        self.text += add_surrogate(data)

    def close(self) -> None:
        super().close()
        for o in self.stack:
            self.errors.append(f"line {o.line}: tag <{o.tag}> is not closed")


def _strip(text: str, entities: list[Entity]) -> tuple[str, list[Entity]]:
    """Trim surrounding whitespace like Telegram does, shifting/clamping entities."""
    lead = len(text) - len(text.lstrip())
    stripped = text.strip()
    end = len(stripped)
    out = []
    for e in entities:
        start = max(e["offset"] - lead, 0)
        stop = min(e["offset"] + e["length"] - lead, end)
        if stop > start:
            out.append({**e, "offset": start, "length": stop - start})
    return stripped, out


def parse_html(source: str) -> ParsedText:
    """Parse Telegram-HTML. Raises FormatError with all problems found."""
    parser = _Parser()
    parser.feed(source.replace("\r\n", "\n"))
    parser.close()
    if parser.errors:
        raise FormatError(parser.errors)
    text, entities = _strip(parser.text, [e for e in parser.entities if e["length"] > 0])
    entities.sort(key=lambda e: (e["offset"], -e["length"]))
    return ParsedText(del_surrogate(text), entities)


def _open_tag(e: Entity) -> tuple[str, str]:
    t = e["type"]
    if t == "text_url":
        return f'<a href="{html.escape(e["url"])}">', "</a>"
    if t == "text_mention":
        return f'<a href="tg://user?id={e["user_id"]}">', "</a>"
    if t == "custom_emoji":
        return f'<tg-emoji emoji-id="{e["document_id"]}">', "</tg-emoji>"
    if t == "pre":
        lang = e.get("language")
        return (f'<pre><code class="language-{html.escape(lang)}">', "</code></pre>") if lang else ("<pre>", "</pre>")
    if t == "blockquote":
        return ("<blockquote expandable>" if e.get("collapsed") else "<blockquote>"), "</blockquote>"
    simple = {"bold": "b", "italic": "i", "underline": "u", "strike": "s", "spoiler": "tg-spoiler", "code": "code"}
    if t in simple:
        return f"<{simple[t]}>", f"</{simple[t]}>"
    return "", ""  # auto-detected types (url, mention, hashtag...) need no markup


def to_html(text: str, entities: list[Entity]) -> str:
    """Render (text, entities) back to Telegram-HTML for the editor."""
    s = add_surrogate(text)
    inserts: list[tuple[int, int, int, str]] = []  # (position, kind 0=close 1=open, order, markup)
    for e in entities:
        open_, close = _open_tag(e)
        if not open_:
            continue
        start, end = e["offset"], e["offset"] + e["length"]
        inserts.append((start, 1, -e["length"], open_))
        inserts.append((end, 0, e["length"], close))
    inserts.sort(key=lambda i: (i[0], i[1], i[2]))

    out, pos = [], 0
    for at, _, _, markup in inserts:
        out.append(html.escape(del_surrogate(s[pos:at]), quote=False))
        out.append(markup)
        pos = at
    out.append(html.escape(del_surrogate(s[pos:]), quote=False))
    return "".join(out)


# ---- Telethon TL conversion ----

_TL_TO_TYPE: dict[type, str] = {
    tl.MessageEntityBold: "bold",
    tl.MessageEntityItalic: "italic",
    tl.MessageEntityUnderline: "underline",
    tl.MessageEntityStrike: "strike",
    tl.MessageEntitySpoiler: "spoiler",
    tl.MessageEntityCode: "code",
    tl.MessageEntityPre: "pre",
    tl.MessageEntityTextUrl: "text_url",
    tl.MessageEntityMentionName: "text_mention",
    tl.MessageEntityBlockquote: "blockquote",
    tl.MessageEntityCustomEmoji: "custom_emoji",
    tl.MessageEntityUrl: "url",
    tl.MessageEntityEmail: "email",
    tl.MessageEntityMention: "mention",
    tl.MessageEntityHashtag: "hashtag",
    tl.MessageEntityCashtag: "cashtag",
    tl.MessageEntityBotCommand: "bot_command",
    tl.MessageEntityPhone: "phone",
    tl.MessageEntityBankCard: "bank_card",
}


def entities_from_tl(entities: list[Any] | None) -> list[Entity]:
    """Telethon message entities (e.g. from a message in Saved Messages) -> internal format."""
    out: list[Entity] = []
    for e in entities or []:
        type_ = _TL_TO_TYPE.get(type(e))
        if type_ is None:
            continue
        item: Entity = {"type": type_, "offset": e.offset, "length": e.length}
        if isinstance(e, tl.MessageEntityTextUrl):
            item["url"] = e.url
        elif isinstance(e, tl.MessageEntityMentionName):
            item["user_id"] = e.user_id
        elif isinstance(e, tl.MessageEntityPre):
            item["language"] = e.language or ""
        elif isinstance(e, tl.MessageEntityBlockquote) and e.collapsed:
            item["collapsed"] = True
        elif isinstance(e, tl.MessageEntityCustomEmoji):
            item["document_id"] = e.document_id
        out.append(item)
    return out


def entities_to_tl(entities: list[Entity]) -> list[Any]:
    """Internal format -> Telethon entities for sending. Auto-detected types are skipped."""
    out: list[Any] = []
    for e in entities:
        o, n, t = e["offset"], e["length"], e["type"]
        match t:
            case "bold":
                out.append(tl.MessageEntityBold(o, n))
            case "italic":
                out.append(tl.MessageEntityItalic(o, n))
            case "underline":
                out.append(tl.MessageEntityUnderline(o, n))
            case "strike":
                out.append(tl.MessageEntityStrike(o, n))
            case "spoiler":
                out.append(tl.MessageEntitySpoiler(o, n))
            case "code":
                out.append(tl.MessageEntityCode(o, n))
            case "pre":
                out.append(tl.MessageEntityPre(o, n, e.get("language") or ""))
            case "text_url":
                out.append(tl.MessageEntityTextUrl(o, n, e["url"]))
            case "text_mention":
                # Telethon resolves tg://user?id= links into an input mention when sending.
                out.append(tl.MessageEntityTextUrl(o, n, f"tg://user?id={e['user_id']}"))
            case "blockquote":
                out.append(tl.MessageEntityBlockquote(o, n, collapsed=bool(e.get("collapsed"))))
            case "custom_emoji":
                out.append(tl.MessageEntityCustomEmoji(o, n, e["document_id"]))
            case _ if t in AUTO_DETECTED:
                continue
            case _:
                raise ValueError(f"Unknown entity type: {t}")
    return out


# ---- Premium helpers ----


def has_custom_emoji(entities: list[Entity]) -> bool:
    return any(e["type"] == "custom_emoji" for e in entities)


def without_custom_emoji(entities: list[Entity]) -> list[Entity]:
    """Fallback for non-Premium senders: the emoji inside <tg-emoji> stays as a regular emoji."""
    return [e for e in entities if e["type"] != "custom_emoji"]
