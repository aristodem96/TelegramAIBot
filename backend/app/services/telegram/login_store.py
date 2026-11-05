"""Pending phone logins (between "send code" and "enter code / 2FA") kept in Redis with TTL."""

import json
import secrets
from dataclasses import asdict, dataclass

from redis.asyncio import Redis

from app.core import crypto

LOGIN_TTL_SECONDS = 600
_KEY = "tg_login:{}"


@dataclass
class PendingLogin:
    user_id: int
    phone: str
    phone_code_hash: str
    session: str  # temporary StringSession holding the auth key used to request the code
    api_id: int | None = None
    api_hash: str | None = None
    proxy_enc: str | None = None
    password_required: bool = False


class LoginStore:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def save(self, login: PendingLogin, login_id: str | None = None) -> str:
        login_id = login_id or secrets.token_urlsafe(16)
        payload = crypto.encrypt(json.dumps(asdict(login)))
        await self._redis.set(_KEY.format(login_id), payload, ex=LOGIN_TTL_SECONDS)
        return login_id

    async def get(self, login_id: str) -> PendingLogin | None:
        raw = await self._redis.get(_KEY.format(login_id))
        if raw is None:
            return None
        return PendingLogin(**json.loads(crypto.decrypt(raw if isinstance(raw, str) else raw.decode())))

    async def delete(self, login_id: str) -> None:
        await self._redis.delete(_KEY.format(login_id))
