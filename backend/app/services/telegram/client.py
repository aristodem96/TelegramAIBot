"""Factory for Telethon clients built from stored (encrypted) account data."""

import json
from typing import Any, Literal

from pydantic import BaseModel
from telethon import TelegramClient
from telethon.network import ConnectionTcpMTProxyRandomizedIntermediate
from telethon.sessions import StringSession

from app.core import crypto
from app.core.config import get_settings
from app.models import TgAccount


class TelegramConfigError(Exception):
    pass


class ProxyConfig(BaseModel):
    type: Literal["socks5", "http", "mtproto"]
    host: str
    port: int
    username: str | None = None
    password: str | None = None
    secret: str | None = None  # mtproto only

    def client_kwargs(self) -> dict[str, Any]:
        if self.type == "mtproto":
            if not self.secret:
                raise TelegramConfigError("MTProto proxy requires secret")
            return {
                "connection": ConnectionTcpMTProxyRandomizedIntermediate,
                "proxy": (self.host, self.port, self.secret),
            }
        proxy: dict[str, Any] = {"proxy_type": self.type, "addr": self.host, "port": self.port, "rdns": True}
        if self.username:
            proxy |= {"username": self.username, "password": self.password}
        return {"proxy": proxy}


class DeviceInfo(BaseModel):
    device_model: str | None = None
    system_version: str | None = None
    app_version: str | None = None
    lang_code: str | None = None
    system_lang_code: str | None = None

    def client_kwargs(self) -> dict[str, str]:
        return {k: v for k, v in self.model_dump().items() if v}


def resolve_api_credentials(api_id: int | None, api_hash: str | None) -> tuple[int, str]:
    settings = get_settings()
    if api_id and not api_hash and settings.tg_default_api_hash:
        # api_hash is used only during login; an existing session needs just the right api_id.
        api_hash = settings.tg_default_api_hash.get_secret_value()
    if api_id and api_hash:
        return api_id, api_hash
    if settings.tg_default_api_id and settings.tg_default_api_hash:
        return settings.tg_default_api_id, settings.tg_default_api_hash.get_secret_value()
    raise TelegramConfigError("No api_id/api_hash: set account credentials or TG_DEFAULT_API_ID/TG_DEFAULT_API_HASH")


def build_client(
    session: str | None,
    api_id: int | None = None,
    api_hash: str | None = None,
    proxy: ProxyConfig | None = None,
    device: DeviceInfo | None = None,
) -> TelegramClient:
    resolved_id, resolved_hash = resolve_api_credentials(api_id, api_hash)
    return TelegramClient(
        StringSession(session),
        resolved_id,
        resolved_hash,
        flood_sleep_threshold=0,  # never sleep silently: FloodWait is handled explicitly by callers
        **(proxy.client_kwargs() if proxy else {}),
        **(device.client_kwargs() if device else {}),
    )


def encrypt_proxy(proxy: ProxyConfig | None) -> str | None:
    return crypto.encrypt(proxy.model_dump_json()) if proxy else None


def decrypt_proxy(value: str | None) -> ProxyConfig | None:
    return ProxyConfig(**json.loads(crypto.decrypt(value))) if value else None


def client_for_account(account: TgAccount) -> TelegramClient:
    return build_client(
        crypto.decrypt(account.session_enc),
        account.api_id,
        crypto.decrypt(account.api_hash_enc) if account.api_hash_enc else None,
        decrypt_proxy(account.proxy_enc),
        DeviceInfo(**account.device) if account.device else None,
    )
