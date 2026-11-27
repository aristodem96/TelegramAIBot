"""Starts the worker processes (ADR-068): `python -m app.workers.launcher`.

One process (WORKER_SHARDS=1, the default): arq itself, exactly as before. Several: one arq worker per process number
(WORKER_SHARD), each with its own queue and its own accounts. A stop signal goes to all of them, and each finishes its
jobs in progress (job_completion_wait); when one of them ends by itself, the others are stopped too, so the container
restarts as a whole and no account stays without its process."""

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any

from app.core.config import get_settings

COMMAND = ["arq", "app.workers.tg_worker.WorkerSettings"]
POLL_SECONDS = 1.0


def run(
    shards: int,
    *,
    popen: Callable[..., Any] = subprocess.Popen,
    execvp: Callable[[str, list[str]], Any] = os.execvp,
    sleep: Callable[[float], Any] = time.sleep,
) -> int:
    if shards == 1:
        execvp(COMMAND[0], COMMAND)  # the container's process is arq itself: signals reach it directly
        return 0  # only a stand-in execvp returns
    children = [popen(COMMAND, env={**os.environ, "WORKER_SHARD": str(n)}) for n in range(shards)]
    stopping = False

    def forward(signum: int, _frame: Any = None) -> None:
        """Once per process: a second signal could reach a worker that is already closing (its connections) after arq
        has given its own signal handling back, and kill it on the spot."""
        nonlocal stopping
        stopping = True
        for child in children:
            if child.poll() is None:
                child.send_signal(signum)

    signal.signal(signal.SIGTERM, forward)
    signal.signal(signal.SIGINT, forward)
    while all(child.poll() is None for child in children):
        sleep(POLL_SECONDS)
    if not stopping:  # one has ended by itself: the others stop as well
        forward(signal.SIGTERM)
    codes = [child.wait() for child in children]
    return next((code if code > 0 else 128 - code for code in codes if code), 0)  # killed by a signal: 128 + its number


if __name__ == "__main__":
    sys.exit(run(get_settings().worker_shards))
