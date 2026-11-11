"""Who wrote to the account privately since the last check (ADR-038, fixed 2026-11-11).

The latest dialogs alone miss people: an account in hundreds of active groups gets its private chat pushed out of the
first page of dialogs within seconds. So every check also reads the account's common update sequence
(`updates.getDifference` from the state saved at the previous check). It carries private chats and basic groups only
(supergroups and channels have their own sequences), so it stays small however many groups the account is in.
People found there (and people of the latest dialogs who wait for their reply delay) are watched in Redis until they
are answered or need no answer, and their dialogs are read with `messages.getPeerDialogs`.
getDifference only reads: it changes nothing for the account or its other connections.
"""

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis
from telethon import TelegramClient
from telethon.tl.functions.messages import GetPeerDialogsRequest
from telethon.tl.functions.updates import GetDifferenceRequest, GetStateRequest
from telethon.tl.types import InputDialogPeer, InputPeerUser, Message, PeerUser, UpdateNewMessage, User
from telethon.tl.types.updates import Difference, DifferenceEmpty, DifferenceSlice, DifferenceTooLong

log = logging.getLogger(__name__)

KEEP_SECONDS = 3 * 86400  # saved state and watched people are forgotten after this long without a check
MAX_SLICES = 10  # parts of one difference read per check; the rest is read on the next check
PEERS_PER_CALL = 100


@dataclass(slots=True)
class PrivateChat:
    """A private dialog read by getPeerDialogs: the same fields the check uses from a Telethon `Dialog`."""

    entity: User
    message: Any  # the last message: id, out, date
    unread_count: int
    is_user: bool = True


class Inbox:
    def __init__(self, redis: Redis, account_id: int) -> None:
        self.redis = redis
        self.state_key = f"auto_reply:state:{account_id}"
        self.watch_key = f"auto_reply:watch:{account_id}"

    async def collect(self, client: TelegramClient) -> int:
        """Read new private messages since the previous check and watch their senders. Returns how many were added.
        The first check only saves the current state (earlier messages are found in the latest dialogs)."""
        raw = await self.redis.get(self.state_key)
        if raw is None:
            state = await client(GetStateRequest())
            await self._save_state(state.pts, state.date, state.qts)
            return 0
        saved = json.loads(raw)
        pts, qts = saved["pts"], saved["qts"]
        date = datetime.fromtimestamp(saved["date"], UTC)
        found: dict[int, User] = {}
        for _ in range(MAX_SLICES):
            diff = await client(GetDifferenceRequest(pts=pts, date=date, qts=qts))
            if isinstance(diff, DifferenceEmpty):
                date = diff.date or date
                break
            if isinstance(diff, DifferenceTooLong):  # too much missed: go on from the server's point
                log.info("Auto-reply inbox of %s: difference too long", self.state_key)
                pts = diff.pts
                break
            users = {u.id: u for u in diff.users if isinstance(u, User)}
            messages = list(diff.new_messages) + [
                u.message for u in diff.other_updates if isinstance(u, UpdateNewMessage)
            ]
            for message in messages:
                if isinstance(message, Message) and not message.out and isinstance(message.peer_id, PeerUser):
                    user = users.get(message.peer_id.user_id)
                    if user is not None and user.access_hash is not None:
                        found[user.id] = user
            state = diff.intermediate_state if isinstance(diff, DifferenceSlice) else diff.state
            pts, date, qts = state.pts, state.date, state.qts
            if isinstance(diff, Difference):
                break
        if found:
            await self.redis.hset(
                self.watch_key, mapping={str(uid): str(user.access_hash) for uid, user in found.items()}
            )
            await self.redis.expire(self.watch_key, KEEP_SECONDS)
        await self._save_state(pts, date, qts)
        return len(found)

    async def chats(self, client: TelegramClient, skip: set[int]) -> list[PrivateChat]:
        """Dialogs of the watched people (except `skip`: already in the latest dialogs)."""
        watched = {int(k): int(v) for k, v in (await self.redis.hgetall(self.watch_key)).items()}
        peers = [InputPeerUser(uid, access_hash) for uid, access_hash in watched.items() if uid not in skip]
        result: list[PrivateChat] = []
        for i in range(0, len(peers), PEERS_PER_CALL):
            part = peers[i : i + PEERS_PER_CALL]
            answer = await client(GetPeerDialogsRequest(peers=[InputDialogPeer(p) for p in part]))
            users = {u.id: u for u in answer.users if isinstance(u, User)}
            last = {(m.peer_id.user_id, m.id): m for m in answer.messages if isinstance(m.peer_id, PeerUser)}
            for dialog in answer.dialogs:
                if not isinstance(dialog.peer, PeerUser) or dialog.peer.user_id not in users:
                    continue
                uid = dialog.peer.user_id
                message = last.get((uid, dialog.top_message))
                if message is not None:
                    result.append(PrivateChat(users[uid], message, dialog.unread_count))
        return result

    async def watch_only(self, people: list[User]) -> None:
        """Watch exactly these people (still waiting for their answer); everyone else needs none any more."""
        mapping = {str(u.id): str(u.access_hash) for u in people if u.access_hash is not None}
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.delete(self.watch_key)
            if mapping:
                pipe.hset(self.watch_key, mapping=mapping)
                pipe.expire(self.watch_key, KEEP_SECONDS)
            await pipe.execute()

    async def _save_state(self, pts: int, date: datetime | None, qts: int) -> None:
        stamp = int((date or datetime.now(UTC)).timestamp())
        await self.redis.set(self.state_key, json.dumps({"pts": pts, "date": stamp, "qts": qts}), ex=KEEP_SECONDS)
