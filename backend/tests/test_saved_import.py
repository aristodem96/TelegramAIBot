from datetime import UTC, datetime

from telethon.tl.types import Message, MessageMediaPhoto, MessageService, PeerUser, Photo

from app.services.telegram.saved_import import group_saved

D = datetime(2026, 11, 5, tzinfo=UTC)


def msg(id_: int, text: str = "", grouped_id: int | None = None, photo: bool = False) -> Message:
    media = (
        MessageMediaPhoto(photo=Photo(id=id_, access_hash=1, file_reference=b"", date=D, sizes=[], dc_id=2))
        if photo
        else None
    )
    return Message(id=id_, peer_id=PeerUser(1), date=D, message=text, media=media, grouped_id=grouped_id)


def test_group_saved_albums_text_and_service() -> None:
    items = group_saved(
        [
            msg(9, "plain text"),
            MessageService(id=8, peer_id=PeerUser(1), date=D, action=None),
            msg(7, "", grouped_id=5, photo=True),
            msg(6, "album caption", grouped_id=5, photo=True),
            msg(4, ""),  # empty: skipped
        ]
    )
    assert [(i.message_id, i.preview, i.media) for i in items] == [
        (9, "plain text", []),
        (7, "album caption", ["photo", "photo"]),
    ]
