from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field

from app.models.enums import LimitKind, Restriction, SubscriptionState, UserRole, UserStatus
from app.schemas.billing import PaymentOut, SubscriptionOut
from app.schemas.common import ApiModel


class AuditOut(ApiModel):
    """One entry of the audit log: who did what to which object."""

    id: int
    created_at: datetime
    actor_id: int | None
    actor_email: str | None
    action: str
    target_type: str | None
    target_id: int | None
    data: dict[str, Any] | None
    ip: str | None


class AdminUserRow(ApiModel):
    """A user in the admin list."""

    id: int
    email: str | None
    username: str | None
    role: UserRole
    status: UserStatus
    created_at: datetime
    last_login_at: datetime | None
    plan_code: str | None
    plan_state: SubscriptionState
    active_until: datetime | None
    accounts: int
    active_campaigns: int
    sent_7d: int
    failed_7d: int
    has_note: bool
    restricted: bool  # own limits or forbidden features are set


class UserCounts(ApiModel):
    accounts: int
    posts: int
    campaigns: int
    active_campaigns: int
    publications: int
    ai_requests: int


class AdminUserDetail(AdminUserRow):
    """The card of a user: profile, subscription with usage, own limits, payments, recent audit entries."""

    tg_user_id: int | None
    timezone: str
    blocked_reason: str | None
    admin_note: str | None
    limit_overrides: dict[str, int | None]
    restrictions: list[Restriction]
    subscription: SubscriptionOut
    counts: UserCounts
    payments: list[PaymentOut]
    audit: list[AuditOut]


class BlockIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500, description="Shown to the user; written to the audit log")


class RestrictionsIn(BaseModel):
    """Replaces the user's own limits and forbidden features; empty = none. A limit of `null` means unlimited."""

    limit_overrides: dict[LimitKind, Annotated[int, Field(ge=0, le=1_000_000)] | None] = Field(default_factory=dict)
    restrictions: list[Restriction] = Field(default_factory=list)


class GrantIn(BaseModel):
    plan_code: str = Field(min_length=1, max_length=32)
    days: int = Field(ge=1, le=3650)


class RoleIn(BaseModel):
    role: UserRole


class NoteIn(BaseModel):
    note: str | None = Field(default=None, max_length=4000)


class PasswordResetOut(BaseModel):
    temporary_password: str = Field(description="Shown once: give it to the user, who changes it after logging in")


class StoppedOut(BaseModel):
    stopped: int
