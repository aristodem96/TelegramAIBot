from datetime import datetime

from app.models.enums import AccountStatus, SpamStatus
from app.schemas.common import ApiModel


class AccountOut(ApiModel):
    """An account as the panel sees it. Never contains the session, api_hash or proxy credentials."""

    id: int
    tg_user_id: int
    phone: str | None
    username: str | None
    first_name: str | None
    is_premium: bool

    status: AccountStatus
    paused_until: datetime | None
    last_error: str | None
    spam_status: SpamStatus | None
    spam_until: datetime | None
    spam_checked_at: datetime | None

    has_own_api: bool  # own api_id / api_hash (otherwise the service defaults are used)
    has_proxy: bool

    # Own sending pace / limits; null = defaults, 0 = no limit.
    send_interval_seconds: int | None
    max_messages_per_hour: int | None
    max_messages_per_day: int | None
    max_comments_per_hour: int | None
    max_comments_per_day: int | None

    chats_count: int  # chats the account is a member of
    last_connected_at: datetime | None
    chats_synced_at: datetime | None
    created_at: datetime
