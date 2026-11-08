"""When an account's Premium started and ends (ADR-034). Telegram tells only whether Premium is on: the start is the
moment the service saw it appear, the end is known when the user gives the term (or a date)."""

import calendar
from datetime import datetime

from app.models import TgAccount


def track_premium(account: TgAccount, is_premium: bool, now: datetime) -> None:
    """Records the moment Premium appears; forgets the dates when it is gone. Accounts that already had Premium
    before the service started watching keep an unknown start."""
    if is_premium and not account.is_premium:
        account.premium_since = now
        if account.premium_until is not None and account.premium_until <= now:
            account.premium_until = None  # a date left from an earlier period
    elif not is_premium:
        account.premium_since = None
        account.premium_until = None
    account.is_premium = is_premium
    account.premium_checked_at = now


def add_months(start: datetime, months: int) -> datetime:
    """The same day `months` later (the last day of a shorter month: 31 Jan + 1 = 28/29 Feb)."""
    month = start.month - 1 + months
    year, month = start.year + month // 12, month % 12 + 1
    return start.replace(year=year, month=month, day=min(start.day, calendar.monthrange(year, month)[1]))
