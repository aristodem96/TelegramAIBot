from telethon.tl.types import Message, MessageReplies, MessageService, PeerChannel

from app.services.telegram.comments import ChannelPost, choose_comment_post, group_posts


def msg(id_: int, comments: bool = True, grouped_id: int | None = None) -> Message:
    replies = MessageReplies(replies=0, replies_pts=0, comments=comments) if comments is not None else None
    return Message(id=id_, peer_id=PeerChannel(1), date=None, message="", replies=replies, grouped_id=grouped_id)


def test_group_posts_albums_and_service() -> None:
    messages = [
        msg(10),
        MessageService(id=9, peer_id=PeerChannel(1), date=None, action=None),
        msg(8, comments=False, grouped_id=77),  # album: 8,7,6 -> one post, thread on 6
        msg(7, comments=False, grouped_id=77),
        msg(6, comments=True, grouped_id=77),
        msg(5, comments=False),
        msg(4),
    ]
    assert group_posts(messages) == [
        ChannelPost(10, True),
        ChannelPost(6, True),
        ChannelPost(5, False),
        ChannelPost(4, True),
    ]


def test_choose_post_by_offset() -> None:
    posts = [ChannelPost(10, True), ChannelPost(6, True), ChannelPost(5, False), ChannelPost(4, True)]
    assert choose_comment_post(posts, 1) == 10
    assert choose_comment_post(posts, 2) == 6
    assert choose_comment_post(posts, 3) == 4  # comments off on #5 -> next older
    assert choose_comment_post(posts, 5) is None
    assert choose_comment_post(posts, 0) == 10
