from app.models import TgAccount


def account_name(a: TgAccount) -> str:
    """How the panel calls an account in lists: the @username first (it tells accounts apart), then the name
    ("@bobby · Bob"); without a username the name, else the phone, else the id."""
    if a.username:
        return f"@{a.username} · {a.first_name}" if a.first_name else f"@{a.username}"
    return a.first_name or a.phone or f"#{a.id}"
