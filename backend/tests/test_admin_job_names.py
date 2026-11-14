"""Every job the worker can run has a human name in the admin's queue list, in every language of the panel."""

import json
from pathlib import Path

import pytest

from app.workers.tg_worker import WorkerSettings

LOCALES = Path(__file__).resolve().parents[2] / "frontend" / "src" / "i18n" / "locales"


def job_names() -> set[str]:
    names = {getattr(f, "name", None) or f.__name__ for f in WorkerSettings.functions}
    return names | {c.coroutine.__name__ for c in WorkerSettings.cron_jobs}


@pytest.mark.parametrize("language", ["uk", "en", "ru"])
def test_every_worker_job_has_a_name_in_the_admin_queue(language) -> None:
    path = LOCALES / f"{language}.json"
    if not path.exists():
        pytest.skip("the frontend sources are not here")
    names = json.loads(path.read_text(encoding="utf-8"))["admin"]["system"]["fn"]
    missing = sorted(n for n in job_names() if n not in names)
    assert not missing, f"jobs without a name in the admin queue ({language}): {missing}"
