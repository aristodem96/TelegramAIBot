from datetime import datetime
from typing import Any

from pydantic import BaseModel

from app.models.enums import ProblemSeverity, ProblemType


class ProblemOut(BaseModel):
    """An open problem with names for display; `details` carries the numbers the panel puts in its text."""

    id: int
    type: ProblemType
    severity: ProblemSeverity
    account_id: int | None
    account_name: str | None
    chat_id: int | None
    chat_title: str | None
    campaign_id: int | None
    campaign_name: str | None
    details: dict[str, Any] | None
    opened_at: datetime


class ProblemSummaryOut(BaseModel):
    critical: int
    serious: int
    warning: int
    total: int
