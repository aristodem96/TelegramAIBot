from enum import StrEnum

from sqlalchemy import Enum as SAEnum


def str_enum(enum_cls: type[StrEnum]) -> SAEnum:
    """Store enums as VARCHAR (no native PG enum) so adding values needs no migration."""
    return SAEnum(enum_cls, native_enum=False, length=32, values_callable=lambda e: [m.value for m in e])


class UserRole(StrEnum):
    USER = "user"
    SUPPORT = "support"
    ADMIN = "admin"
    OWNER = "owner"


class UserStatus(StrEnum):
    ACTIVE = "active"
    BLOCKED = "blocked"


class AccountStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"  # FloodWait or manual pause, see paused_until
    DEAD = "dead"  # session revoked / account deleted
    DISCONNECTED = "disconnected"


class ChatType(StrEnum):
    GROUP = "group"
    SUPERGROUP = "supergroup"


class AccountEventType(StrEnum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    STATUS_CHANGED = "status_changed"
    PREMIUM_CHANGED = "premium_changed"
    FLOOD_WAIT = "flood_wait"
    CHATS_SYNCED = "chats_synced"
    ERROR = "error"


class PostSource(StrEnum):
    EDITOR = "editor"
    IMPORT = "import"
    AI = "ai"


class PublicationStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    SKIPPED = "skipped"
    RETRY = "retry"
