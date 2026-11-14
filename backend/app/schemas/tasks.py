from datetime import datetime
from typing import Literal

from app.schemas.common import ApiModel

TaskKind = Literal["search", "collection", "join", "campaign", "profile", "import", "interaction", "premium"]


class ActiveTaskOut(ApiModel):
    """One thing of the user that is being done right now (the "Active tasks" block of the dashboard)."""

    kind: TaskKind
    id: int
    title: str  # what it is about: the topic, the links, the name of the campaign
    state: str  # kind-specific: running / queued / joining / building / sharing / active / applying / importing
    stage: str | None = None  # a search: its step (keywords / search / rating / similar / measure)
    done: int | None = None  # progress: how many are done of `total`; null = no counter
    total: int | None = None
    started_at: datetime
    next_at: datetime | None = None  # a campaign: its next run
    to: str  # the panel page where it is followed
