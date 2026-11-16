"""Premium bought for an account by card through @PremiumBot (ADR-045). The card number never gets here: the browser
gives it to the payment provider and the service only holds the one-time token for the seconds the payment takes."""

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.models.enums import PremiumOrderStatus, str_enum


class PremiumOrder(TimestampMixin, Base):
    __tablename__ = "premium_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("tg_accounts.id", ondelete="CASCADE"), index=True)
    status: Mapped[PremiumOrderStatus] = mapped_column(
        str_enum(PremiumOrderStatus), default=PremiumOrderStatus.QUOTING, index=True
    )
    amount: Mapped[int | None] = mapped_column(Integer)  # in the smallest unit of the currency (18999 = 189.99)
    currency: Mapped[str | None] = mapped_column(String(8))
    provider: Mapped[str | None] = mapped_column(String(32))  # smartglocal / stripe ...: who takes the card
    tokenize_url: Mapped[str | None] = mapped_column(Text)  # where the browser sends the card (public, not a secret)
    public_token: Mapped[str | None] = mapped_column(String(256))  # the provider's public key for the account
    invoice_msg_id: Mapped[int | None] = mapped_column(BigInteger)  # the invoice message in the chat with @PremiumBot
    verification_url: Mapped[str | None] = mapped_column(Text)  # 3-D Secure page
    attempts: Mapped[int] = mapped_column(Integer, default=0)  # looks for Premium after the payment
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_text: Mapped[str | None] = mapped_column(Text)
    # Talked to Telegram through the account's backup session (ADR-055: Telegram refuses payments to an iPhone app).
    via_backup: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # ADR-056: switch the monthly renewal off right after the payment (`/stop` to @PremiumBot), and how it went:
    # None (not asked) / stopping / stopped / failed; `renewal_note` - the bot's last answer.
    stop_renewal: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    renewal: Mapped[str | None] = mapped_column(String(16))
    renewal_note: Mapped[str | None] = mapped_column(Text)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
