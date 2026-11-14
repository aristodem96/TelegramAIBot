from typing import Literal

from pydantic import BaseModel


class JobRef(BaseModel):
    """A background job started by a request: `id` is what it works on (an account), `job_id` is how to follow it."""

    id: int
    job_id: str


class JobStateOut(BaseModel):
    job_id: str
    # queued (waiting, possibly deferred on purpose), running, done, failed, gone (finished long ago, no trace left)
    state: Literal["queued", "running", "done", "failed", "gone"]
    result: str | None = None  # what the job reported: "cleared 4", "failed AuthKeyUnregisteredError", ...
