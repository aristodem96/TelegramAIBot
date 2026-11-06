"""Guards between the API and the web panel (frontend/): the generated schema is current, error codes are translated."""

import json
import re
from pathlib import Path

import pytest

from app.main import create_app

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"

pytestmark = pytest.mark.skipif(not FRONTEND.exists(), reason="no frontend/ in this checkout")


def test_frontend_openapi_is_current():
    """After changing the API run `npm run api:gen` in frontend/ (exports the schema and regenerates the TS types)."""
    committed = json.loads((FRONTEND / "openapi.json").read_text(encoding="utf-8"))
    current = json.loads(json.dumps(create_app().openapi()))
    assert committed == current, "frontend/openapi.json is stale: run `npm run api:gen` in frontend/"


def _codes(path: str) -> set[str]:
    source = (ROOT / "backend" / path).read_text(encoding="utf-8")
    pattern = r'code="([A-Z_]+)"|_unauthorized\(\s*"([A-Z_]+)"|ApiError\(\s*\d+,\s*"([A-Z_]+)"'
    return {next(g for g in m.groups() if g) for m in re.finditer(pattern, source)}


def test_auth_error_codes_are_translated_in_every_language():
    codes = _codes("app/services/auth.py") | _codes("app/api/deps.py")
    codes |= {"VALIDATION_ERROR", "NOT_FOUND", "INTERNAL_ERROR"}
    assert {"INVALID_CREDENTIALS", "TOKEN_EXPIRED", "TOO_MANY_ATTEMPTS", "REFRESH_INVALID"} <= codes  # the regex works
    for lang in ("uk", "en", "ru"):
        errors = json.loads((FRONTEND / "src/i18n/locales" / f"{lang}.json").read_text(encoding="utf-8"))["errors"]
        missing = sorted(codes - set(errors))
        assert not missing, f"{lang}.json lacks translations for error codes: {missing}"
