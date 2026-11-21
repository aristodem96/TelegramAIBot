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
    pattern = "|".join(
        [
            r'code="([A-Z_]+)"',
            r'_unauthorized\(\s*"([A-Z_]+)"',
            r'ApiError\(\s*\d+,\s*"([A-Z_]+)"',
            r'_fail\(\s*item,\s*"([A-Z_]+)"',
            r'Rejected\([^,]+,\s*"([A-Z_]+)"',
        ]
    )
    return {next(g for g in m.groups() if g) for m in re.finditer(pattern, source)}


def test_error_codes_are_translated_in_every_language():
    files = [
        "app/services/auth.py",
        "app/services/google_login.py",
        "app/api/deps.py",
        "app/api/v1/accounts.py",
        "app/services/telegram/imports.py",
    ]
    codes = set().union(*(_codes(f) for f in files))
    codes |= {"VALIDATION_ERROR", "NOT_FOUND", "INTERNAL_ERROR", "ACCOUNT_ERROR", "PASSWORD_REQUIRED"}
    codes |= {"GOOGLE_LOGIN_DISABLED", "GOOGLE_LOGIN_EXPIRED", "GOOGLE_UNAVAILABLE", "GOOGLE_LOGIN_INVALID"}
    codes |= {"GOOGLE_EMAIL_NOT_VERIFIED", "GOOGLE_NOT_REGISTERED", "GOOGLE_ALREADY_LINKED"}  # _fail in google_login
    codes |= {"INVALID_SESSION_FILE", "INVALID_JSON_FILE"}  # chosen by a conditional expression in imports.py
    # Raised by the AI services (generate / edit / templates); api/v1/ai.py hands them to the panel as they are.
    codes |= {
        "AI_NOT_CONFIGURED", "AI_AUTH", "AI_BAD_REQUEST", "AI_RATE_LIMIT", "AI_UNAVAILABLE", "AI_REFUSED",
        "AI_TRUNCATED", "AI_BAD_OUTPUT", "EMPTY_TASK", "TASK_TOO_LONG", "BRAND_TOO_LONG", "BAD_ACTION", "NO_LANGUAGE",
        "EMPTY_POST", "TOO_MANY_ATTEMPTS",
    }  # fmt: skip
    # Raised by the campaign service (posting/campaigns.py) through api/v1/campaigns.py.
    codes |= {
        "NAME_REQUIRED", "NAME_TOO_LONG", "INVALID_TIMEZONE", "VALUE_OUT_OF_RANGE", "PAUSE_RANGE_INVALID",
        "END_BEFORE_START", "NAIVE_DATETIME", "INVALID_SCHEDULE", "ACCOUNT_NOT_FOUND", "POST_NOT_FOUND",
        "CHAT_NOT_FOUND", "TARGET_ACCOUNT_NOT_IN_CAMPAIGN", "TEMPLATE_NOT_FOUND", "AI_TEMPLATE_REQUIRED",
        "UNKNOWN_FIELDS", "INVALID_VALUE", "NOTHING_TO_RUN", "CAMPAIGN_NOT_READY", "CAMPAIGN_ALREADY_ACTIVE",
        "RUN_AT_IN_PAST", "CAMPAIGN_NOT_ACTIVE", "CAMPAIGN_ACTIVE", "CAMPAIGN_ERROR", "AI_CAMPAIGN_ERROR",
        "CAMPAIGN_ENDED",
        "COMMENT_RANGE_INVALID",
    }  # fmt: skip
    # Retrying a send (api/v1/publications.py); POST_BLOCKED / ACCOUNT_NOT_ACTIVE come from the same service.
    codes |= {"PUBLICATION_NOT_RETRYABLE", "POST_BLOCKED", "ACCOUNT_NOT_ACTIVE"}
    codes |= {"PLAN_NOT_FOUND", "PAYMENTS_UNAVAILABLE", "PAYMENT_PROVIDER_ERROR"}  # checkout (api/v1/billing.py)
    codes |= {"CANNOT_MANAGE_ADMIN", "CANNOT_CHANGE_SELF", "OWNER_ONLY", "FEATURE_RESTRICTED"}  # admin area
    codes |= {"ANNOUNCEMENT_EMPTY"}  # admin settings
    codes |= {"STOP_WORD", "STOP_WORD_EXISTS", "INVALID_STOP_WORD"}  # stop words (services/moderation, admin API)
    codes |= {"PLAN_LIMIT", "SUBSCRIPTION_EXPIRED"}  # the plan allows nothing more (402, services/billing/limits.py)
    assert {"INVALID_CREDENTIALS", "TOKEN_EXPIRED", "BAD_ZIP", "INVALID_PHONE", "ORPHAN_JSON", "IMPORT_FAILED"} <= codes
    for lang in ("uk", "en", "ru"):
        errors = json.loads((FRONTEND / "src/i18n/locales" / f"{lang}.json").read_text(encoding="utf-8"))["errors"]
        missing = sorted(codes - set(errors))
        assert not missing, f"{lang}.json lacks translations for error codes: {missing}"


def _publication_error_codes() -> set[str]:
    """Every `Publication.error_code` the code base can write, found in the places that write it."""
    from app.services.billing.limits import MAINTENANCE, PLAN_LIMIT, SUBSCRIPTION_EXPIRED
    from app.services.moderation.stopwords import STOP_WORD
    from app.services.telegram.errors import CATALOG
    from app.services.telegram.spam import SUSPECTED

    codes = {info.code for info in CATALOG.values()} | {
        SUSPECTED,
        "NETWORK",
        PLAN_LIMIT,
        SUBSCRIPTION_EXPIRED,
        MAINTENANCE,
        STOP_WORD,
    }
    read = lambda path: (ROOT / "backend" / path).read_text(encoding="utf-8")  # noqa: E731
    codes |= set(re.findall(r'result\.error\(\s*"([A-Z_]+)"', read("app/services/posting/validator.py")))
    codes |= set(re.findall(r'PublishOutcome\(\s*[\w.]+,\s*"([A-Z_]+)"', read("app/services/telegram/publisher.py")))
    codes |= set(re.findall(r'_skip_queued\([^,]+,[^,]+,\s*"([A-Z_]+)"', read("app/services/posting/campaigns.py")))
    return codes


def test_publication_error_codes_have_a_plain_explanation_in_every_language():
    """The history page explains every code of a failed / skipped / delayed send: a new code needs `pubError.<CODE>`."""
    codes = _publication_error_codes()
    assert {"CHAT_WRITE_FORBIDDEN", "ACCOUNT_LIMIT", "CAMPAIGN_PAUSED", "SLOW_MODE", "SPAM_SUSPECTED"} <= codes
    for lang in ("uk", "en", "ru"):
        texts = json.loads((FRONTEND / "src/i18n/locales" / f"{lang}.json").read_text(encoding="utf-8"))["pubError"]
        missing = sorted(codes - set(texts))
        assert not missing, f"{lang}.json lacks pubError texts for: {missing}"


def test_campaign_skip_reasons_are_explained_in_every_language():
    """The planner's reasons for skipping a target are shown with a name and a hint on the campaign page."""
    source = (ROOT / "backend/app/services/posting/planner.py").read_text(encoding="utf-8")
    reasons = set(re.findall(r'skipped\.append\(\([^,]+,\s*"([A-Z_]+)"\)\)', source))
    assert {"NO_AVAILABLE_ACCOUNT", "COMMENTS_DISABLED"} <= reasons
    reasons |= {"ACCOUNT_LIMIT", "RUN_BACKLOG"}  # still shown for runs planned before ADR-040 (chats now wait)
    reasons |= {
        "PLAN_LIMIT",
        "SUBSCRIPTION_EXPIRED",
        "MAINTENANCE",
    }  # chosen by the send budget (services/billing/limits.py)
    for lang in ("uk", "en", "ru"):
        locale = json.loads((FRONTEND / "src/i18n/locales" / f"{lang}.json").read_text(encoding="utf-8"))
        for section in ("skip", "skipHint"):
            missing = sorted(reasons - set(locale[section]))
            assert not missing, f"{lang}.json {section} lacks: {missing}"
