"""Country of an account (ADR-033): of its phone number, and where its session logs in from as Telegram sees it."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache

import phonenumbers
from phonenumbers import geocoder
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon import errors as tg_errors
from telethon.tl.functions.account import GetAuthorizationsRequest

from app.models import TgAccount
from app.schemas.accounts import CountryCount

log = logging.getLogger(__name__)

# Names Telegram may use that differ from the ones of the phone number library.
_ALIASES = {
    "russian federation": "RU",
    "usa": "US",
    "united states of america": "US",
    "uk": "GB",
    "great britain": "GB",
    "czechia": "CZ",
    "czech republic": "CZ",
    "turkey": "TR",
    "turkiye": "TR",
    "türkiye": "TR",
    "south korea": "KR",
    "korea": "KR",
    "moldova": "MD",
    "republic of moldova": "MD",
    "netherlands": "NL",
    "the netherlands": "NL",
    "uae": "AE",
}


def phone_country(phone: str | None) -> str | None:
    """ISO 3166 code of the country of a phone number (`380…` or `+380…`); None when unknown."""
    digits = "".join(ch for ch in phone or "" if ch.isdigit())
    if not digits:
        return None
    try:
        region = phonenumbers.region_code_for_number(phonenumbers.parse(f"+{digits}"))
    except phonenumbers.NumberParseException:
        return None
    return region if region and region != "ZZ" else None


@cache
def _names() -> dict[str, str]:
    """English country name -> ISO code, from the example numbers of every region."""
    names: dict[str, str] = {}
    for region in phonenumbers.SUPPORTED_REGIONS:
        example = phonenumbers.example_number(region)
        if example is None:
            continue
        name = geocoder.country_name_for_number(example, "en")
        if name:
            names.setdefault(name.lower(), region)
    return names


def country_code(name: str | None) -> str | None:
    """ISO code for a place as Telegram writes it: "City, Country" or just "Country" (English); None when not
    recognised."""
    key = (name or "").rsplit(",", 1)[-1].strip().lower()
    if not key:
        return None
    if len(key) == 2 and key.isalpha():
        return key.upper()
    return _ALIASES.get(key) or _names().get(key)


@dataclass(frozen=True)
class LoginPlace:
    country: str | None  # as Telegram writes it: "City, Country"
    code: str | None  # ISO, when recognised


async def fetch_login_place(client: TelegramClient) -> LoginPlace | None:
    """Where this session logs in from, as Telegram reports it (the country of the proxy or the server). None when
    Telegram does not answer or asks to wait (the country is optional); a dead session is left to the caller."""
    try:
        result = await client(GetAuthorizationsRequest())
    except tg_errors.UnauthorizedError:
        raise
    except tg_errors.RPCError as exc:
        log.warning("Cannot read the authorizations: %s", exc)
        return None
    current = next((a for a in result.authorizations if getattr(a, "current", False)), None)
    if current is None:
        return None
    country = (current.country or "").strip() or None
    return LoginPlace(country=country, code=country_code(country))


def store_login_place(account: TgAccount, place: LoginPlace | None) -> None:
    """Keeps the last known place when Telegram did not answer this time."""
    if place is None:
        return
    account.login_country = place.country
    account.login_country_code = place.code
    account.login_checked_at = datetime.now(UTC)


def country_filter(country: str) -> ColumnElement[bool]:
    """Accounts with a phone number of the country (ISO code), or `none` - the country is unknown."""
    if country.lower() == "none":
        return TgAccount.phone_country.is_(None)
    return TgAccount.phone_country == country.upper()


async def country_counts(db: AsyncSession, user_id: int | None = None) -> list[CountryCount]:
    """Accounts per phone country (of one user, or of everyone), the most first; unknown last."""
    query = select(TgAccount.phone_country, func.count()).group_by(TgAccount.phone_country)
    if user_id is not None:
        query = query.where(TgAccount.user_id == user_id)
    rows = (await db.execute(query)).all()
    rows.sort(key=lambda r: (r[0] is None, -r[1], r[0] or ""))
    return [CountryCount(code=code, accounts=count) for code, count in rows]
