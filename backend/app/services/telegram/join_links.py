"""Parse join links: public usernames, invite links and chat folder (chatlist) links."""

import re
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import parse_qs, urlparse


class LinkKind(StrEnum):
    USERNAME = "username"  # public group/channel
    INVITE = "invite"  # t.me/+hash, t.me/joinchat/hash
    CHATLIST = "chatlist"  # t.me/addlist/slug


@dataclass(frozen=True, slots=True)
class JoinLink:
    kind: LinkKind
    value: str  # username without @, invite hash or chatlist slug

    def __str__(self) -> str:
        if self.kind == LinkKind.USERNAME:
            return f"@{self.value}"
        if self.kind == LinkKind.INVITE:
            return f"https://t.me/+{self.value}"
        return f"https://t.me/addlist/{self.value}"


class LinkError(ValueError):
    pass


_USERNAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,31}$")
_HASH = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_TME_HOSTS = {"t.me", "telegram.me", "telegram.dog", "www.t.me"}
# t.me paths that are not usernames
_RESERVED = {"joinchat", "addlist", "share", "proxy", "socks", "addstickers", "addemoji", "login", "c", "s"}


def _checked(kind: LinkKind, value: str, raw: str) -> JoinLink:
    pattern = _USERNAME if kind == LinkKind.USERNAME else _HASH
    if not pattern.match(value):
        raise LinkError(f"Invalid link: {raw}")
    return JoinLink(kind, value)


def parse_link(raw: str) -> JoinLink:
    link = raw.strip()
    if not link:
        raise LinkError("Empty link")
    if link.startswith("@"):
        return _checked(LinkKind.USERNAME, link[1:], raw)

    if link.startswith("tg://"):
        url = urlparse(link)
        query = parse_qs(url.query)
        if url.netloc == "join" and query.get("invite"):
            return _checked(LinkKind.INVITE, query["invite"][0], raw)
        if url.netloc == "addlist" and query.get("slug"):
            return _checked(LinkKind.CHATLIST, query["slug"][0], raw)
        if url.netloc == "resolve" and query.get("domain"):
            return _checked(LinkKind.USERNAME, query["domain"][0], raw)
        raise LinkError(f"Unsupported link: {raw}")

    if "://" not in link and "/" in link:
        link = "https://" + link
    if "://" in link:
        url = urlparse(link)
        if url.netloc.lower() not in _TME_HOSTS:
            raise LinkError(f"Not a Telegram link: {raw}")
        parts = [p for p in url.path.split("/") if p]
        if not parts:
            raise LinkError(f"Invalid link: {raw}")
        head = parts[0]
        if head.startswith("+"):
            return _checked(LinkKind.INVITE, head[1:], raw)
        if head == "joinchat" and len(parts) > 1:
            return _checked(LinkKind.INVITE, parts[1], raw)
        if head == "addlist" and len(parts) > 1:
            return _checked(LinkKind.CHATLIST, parts[1], raw)
        if head.lower() in _RESERVED:
            raise LinkError(f"Unsupported link: {raw}")
        return _checked(LinkKind.USERNAME, head, raw)

    return _checked(LinkKind.USERNAME, link, raw)
