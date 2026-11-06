from pydantic import BaseModel, Field

from app.schemas.users import UserOut


class Credentials(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(max_length=128)


class RegisterRequest(Credentials):
    accept_terms: bool


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(max_length=128)


class TokenResponse(BaseModel):
    """The access token goes into `Authorization: Bearer`; the refresh token travels only in an httpOnly cookie."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="Seconds until the access token expires")
    user: UserOut
