from datetime import datetime
from typing import Any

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
