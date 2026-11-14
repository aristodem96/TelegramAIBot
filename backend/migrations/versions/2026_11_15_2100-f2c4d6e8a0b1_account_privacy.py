"""privacy of an account as last read from Telegram: phone number hidden, calls forbidden

Revision ID: f2c4d6e8a0b1
Revises: e1b3c5d7f9a0
Create Date: 2026-11-15 21:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f2c4d6e8a0b1"
down_revision: Union[str, Sequence[str], None] = "e1b3c5d7f9a0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("tg_accounts", sa.Column("phone_hidden", sa.Boolean(), nullable=True))
    op.add_column("tg_accounts", sa.Column("calls_blocked", sa.Boolean(), nullable=True))
    op.add_column("tg_accounts", sa.Column("privacy_checked_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("tg_accounts", "privacy_checked_at")
    op.drop_column("tg_accounts", "calls_blocked")
    op.drop_column("tg_accounts", "phone_hidden")
