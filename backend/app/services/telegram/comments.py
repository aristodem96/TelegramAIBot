"""Choosing the channel post to comment under: the post at position N from the latest (docs/modules/posting.md)."""

from dataclasses import dataclass

from telethon import TelegramClient
from telethon.tl.types import Message, TypeInputPeer

# How many extra recent messages to fetch beyond the offset (albums take several messages each).
FETCH_MARGIN = 30


@dataclass(frozen=True)
class ChannelPost:
    id: int  # message id that carries the comments thread
    comments_enabled: bool


def group_posts(messages: list[Message]) -> list[ChannelPost]:
    """Newest-first channel messages -> newest-first posts. An album (same grouped_id) counts as one post."""
    posts: list[ChannelPost] = []
    seen_groups: dict[int, int] = {}  # grouped_id -> index in posts
    for m in messages:
        if not isinstance(m, Message):
            continue  # service messages (pinned, title changed...) are not posts
        comments = bool(m.replies and m.replies.comments)
        if m.grouped_id is not None and m.grouped_id in seen_groups:
            idx = seen_groups[m.grouped_id]
            if comments and not posts[idx].comments_enabled:
                posts[idx] = ChannelPost(m.id, True)
            continue
        if m.grouped_id is not None:
            seen_groups[m.grouped_id] = len(posts)
        posts.append(ChannelPost(m.id, comments))
    return posts


def choose_comment_post(posts: list[ChannelPost], offset: int) -> int | None:
    """Post at position `offset` (1 = latest); if comments are off for it, the next older post with comments."""
    if offset < 1:
        offset = 1
    for post in posts[offset - 1 :]:
        if post.comments_enabled:
            return post.id
    return None


async def find_comment_post(client: TelegramClient, channel: TypeInputPeer, offset: int) -> int | None:
    messages = await client.get_messages(channel, limit=offset + FETCH_MARGIN)
    return choose_comment_post(group_posts(list(messages)), offset)
