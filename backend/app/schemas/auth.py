from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.links import SourceIn
from app.schemas.users import UserOut


class Credentials(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(max_length=128)
    language: Literal["uk", "ru", "en"] = "uk"  # of a letter, if one is sent (ADR-053)


class RegisterRequest(Credentials):
    accept_terms: bool
    source: SourceIn | None = None  # where the visitor came from (ADR-054)


class VerificationSent(BaseModel):
    """Registration is done, the e-mail must be confirmed with the code from the letter (ADR-053)."""

    verification_required: Literal[True] = True
    email: str


class EmailIn(BaseModel):
    email: str = Field(max_length=255)
    language: Literal["uk", "ru", "en"] = "uk"


class EmailCodeIn(BaseModel):
    """The 6-digit code typed by the user, or the token from the link in the letter."""

    email: str = Field(max_length=255)
    code: str | None = Field(default=None, max_length=12)
    token: str | None = Field(default=None, max_length=128)


class PasswordResetIn(EmailCodeIn):
    password: str = Field(max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(max_length=128)


class TokenResponse(BaseModel):
    """The access token goes into `Authorization: Bearer`; the refresh token travels only in an httpOnly cookie."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="Seconds until the access token expires")
    user: UserOut


class TelegramConfigOut(BaseModel):
    """What the login pages need to show the Telegram button (`enabled` = the server has a bot token and a bot name)."""

    enabled: bool
    bot_username: str | None
    bot_id: int | None  # the number before the colon in the bot token: the pop-up login needs it (not a secret)


class TelegramLoginRequest(BaseModel):
    """The object the Telegram Login Widget gives (`id`, `first_name`, `username`, `photo_url`, `auth_date`, `hash`),
    passed unchanged: the signature covers every field that came. `accept_terms` is needed only to register."""

    auth: dict[str, str | int] = Field(description="The widget's data as received", max_length=16)
    accept_terms: bool = False
    source: SourceIn | None = None  # where the visitor came from, for a new registration (ADR-054)


class GoogleConfigOut(BaseModel):
    """Whether to show the "Continue with Google" button (ADR-059) and the OAuth client id it needs (public)."""

    enabled: bool
    client_id: str | None


class GoogleLoginRequest(BaseModel):
    """The ID token the Google button gives (`credential`). `accept_terms` is needed only to register."""

    credential: str = Field(min_length=20, max_length=4096)
    accept_terms: bool = False
    source: SourceIn | None = None  # where the visitor came from, for a new registration (ADR-054)
