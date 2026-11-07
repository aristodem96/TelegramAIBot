from app.models import TgAccount


def account_name(a: TgAccount) -> str:
    """How the panel calls an account in lists: name, else @username, else phone, else the id."""
    return a.first_name or (f"@{a.username}" if a.username else a.phone) or f"#{a.id}"
