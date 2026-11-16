from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import PremiumOrderStatus
from app.schemas.common import ApiModel


class PremiumCreate(BaseModel):
    """Accounts to buy Premium for: one order each (the price is asked from @PremiumBot, nothing is paid yet)."""

    account_ids: list[int] = Field(min_length=1, max_length=10)
    stop_renewal: bool = True  # ADR-056: switch the monthly renewal off right after the payment


class PremiumPayIn(BaseModel):
    """The one-time token the payment provider gave the browser for the card. Never the card itself."""

    token: str = Field(min_length=8, max_length=2048)


class PremiumOrderOut(ApiModel):
    id: int
    account_id: int
    account_name: str | None = None
    status: PremiumOrderStatus
    amount: int | None  # the smallest unit of the currency: 18999 = 189.99
    currency: str | None
    provider: str | None
    supported: bool = False  # the panel can take the card for this provider
    tokenize_url: str | None = None  # only while the order waits for the card; public, not a secret
    public_token: str | None = None  # the provider's public key; only while the order waits for the card
    verification_url: str | None = None  # 3-D Secure page, only while the bank waits
    error_code: str | None
    error_text: str | None
    paid_until: datetime | None
    stop_renewal: bool = True
    renewal: str | None = None  # stopping / stopped / failed (ADR-056)
    renewal_note: str | None = None  # the bot's last answer
    created_at: datetime
    updated_at: datetime


class PremiumSkipped(BaseModel):
    account_id: int
    reason: str  # ALREADY_PREMIUM / ACCOUNT_NOT_ACTIVE / IN_PROGRESS


class PremiumCreateOut(BaseModel):
    orders: list[PremiumOrderOut]
    skipped: list[PremiumSkipped]
    max_batch: int
