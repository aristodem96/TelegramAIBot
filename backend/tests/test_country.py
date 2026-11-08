from types import SimpleNamespace

import pytest
from telethon import errors as tg_errors

from app.models import TgAccount
from app.services.telegram.country import (
    LoginPlace,
    country_code,
    fetch_login_place,
    phone_country,
    store_login_place,
)


def test_phone_country():
    assert phone_country("380501112233") == "UA"  # Telethon gives the number without "+"
    assert phone_country("+380 50 111 22 33") == "UA"
    assert phone_country("14155552671") == "US"
    assert phone_country("4915112345678") == "DE"
    assert phone_country(None) is None
    assert phone_country("") is None
    assert phone_country("000") is None


def test_country_code_from_the_name_telegram_writes():
    assert country_code("Ukraine") == "UA"
    assert country_code("germany") == "DE"
    assert country_code("United States") == "US"
    assert country_code("Russian Federation") == "RU"
    assert country_code("Netherlands") == "NL"
    assert country_code("nl") == "NL"
    assert country_code("Korosten, Ukraine") == "UA"  # what Telegram really returns (checked live, 2026-11-08)
    assert country_code("Concepción, Chile") == "CL"
    assert country_code("Frankfurt am Main, Germany") == "DE"
    assert country_code("Atlantis") is None
    assert country_code(None) is None


class FakeClient:
    def __init__(self, answer):
        self.answer = answer

    async def __call__(self, request):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def authorizations(*items):
    return SimpleNamespace(authorizations=[SimpleNamespace(**i) for i in items])


async def test_login_place_is_the_current_session():
    client = FakeClient(
        authorizations({"current": False, "country": "Ukraine"}, {"current": True, "country": "Germany"})
    )
    assert await fetch_login_place(client) == LoginPlace(country="Germany", code="DE")


async def test_login_place_is_optional_but_a_dead_session_is_not():
    assert await fetch_login_place(FakeClient(tg_errors.FloodWaitError(request=None, capture=30))) is None
    assert await fetch_login_place(FakeClient(authorizations())) is None
    with pytest.raises(tg_errors.UnauthorizedError):
        await fetch_login_place(FakeClient(tg_errors.AuthKeyUnregisteredError(request=None)))


def test_store_keeps_the_last_known_place():
    account = TgAccount(login_country="Germany", login_country_code="DE")
    store_login_place(account, None)
    assert (account.login_country, account.login_country_code) == ("Germany", "DE")
    store_login_place(account, LoginPlace(country="Poland", code="PL"))
    assert (account.login_country, account.login_country_code) == ("Poland", "PL")
    assert account.login_checked_at is not None
