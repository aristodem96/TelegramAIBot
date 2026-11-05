from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from telethon.tl import types as tl
from telethon.tl.functions.channels import GetFullChannelRequest

from app.models.enums import ChatType
from app.services.telegram import chats as chats_mod
from app.services.telegram.chats import fetch_groups

NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)


def broadcast(id_, title, has_link=False, left=False):
    return tl.Channel(id=id_, title=title, photo=tl.ChatPhotoEmpty(), date=NOW, broadcast=True, has_link=has_link,
                      left=left, access_hash=id_ * 10, participants_count=None)  # fmt: skip


def megagroup(id_, title):
    return tl.Channel(id=id_, title=title, photo=tl.ChatPhotoEmpty(), date=NOW, megagroup=True, access_hash=id_ * 10)


class FakeClient:
    def __init__(self, entities, full=None):
        self.entities = entities
        self.full = full or {}
        self.requests = []

    async def iter_dialogs(self):
        for entity in self.entities:
            yield SimpleNamespace(entity=entity)

    async def __call__(self, request):
        self.requests.append(request)
        assert isinstance(request, GetFullChannelRequest)
        return self.full[request.channel.id]


def full_channel(channel_id, linked_id, chats, participants=500):
    full_chat = tl.ChannelFull(
        id=channel_id, about="", read_inbox_max_id=0, read_outbox_max_id=0, unread_count=0,
        chat_photo=tl.PhotoEmpty(id=0), notify_settings=tl.PeerNotifySettings(), exported_invite=None,
        bot_info=[], pts=0, linked_chat_id=linked_id, participants_count=participants,
    )  # fmt: skip
    return tl.messages.ChatFull(full_chat=full_chat, chats=chats, users=[])


@pytest.fixture(autouse=True)
def no_delay(monkeypatch):
    monkeypatch.setattr(chats_mod, "FULL_CHANNEL_DELAY", 0)


async def test_channels_without_comments_are_synced() -> None:
    plain = broadcast(1, "News")
    client = FakeClient([plain, megagroup(2, "Chat")])
    groups = await fetch_groups(client)
    assert [g.type for g in groups] == [ChatType.CHANNEL, ChatType.SUPERGROUP]
    channel = groups[0]
    assert channel.linked_chat_id is None and channel.access_hash == 10
    assert channel.rights["comments_enabled"] is False and channel.rights["send_text"] is False
    assert not client.requests  # no GetFullChannel for a channel without a discussion group


async def test_channel_with_comments_and_missing_discussion() -> None:
    with_comments = broadcast(1, "A", has_link=True)
    lost_link = broadcast(3, "B", has_link=True)
    discussion = megagroup(2, "A chat")
    client = FakeClient(
        [with_comments, lost_link, broadcast(4, "Left", left=True)],
        full={1: full_channel(1, 2, [with_comments, discussion]), 3: full_channel(3, 99, [lost_link], 70)},
    )
    a, b = await fetch_groups(client)
    assert a.linked_chat_id == -1000000000002 and a.rights["comments_enabled"] and a.rights["send_text"]
    assert b.linked_chat_id is None and not b.rights["comments_enabled"] and b.members_count == 70
