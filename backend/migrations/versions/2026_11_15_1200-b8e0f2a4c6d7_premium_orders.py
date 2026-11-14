"""Premium bought by card through @PremiumBot: orders (ADR-045)

Revision ID: b8e0f2a4c6d7
Revises: a7d9e1f3b5c6
Create Date: 2026-11-15 12:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b8e0f2a4c6d7"
down_revision: Union[str, Sequence[str], None] = "a7d9e1f3b5c6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "premium_orders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("tg_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=True),
        sa.Column("currency", sa.String(8), nullable=True),
        sa.Column("provider", sa.String(32), nullable=True),
        sa.Column("tokenize_url", sa.Text(), nullable=True),
        sa.Column("public_token", sa.String(256), nullable=True),
        sa.Column("invoice_msg_id", sa.BigInteger(), nullable=True),
        sa.Column("verification_url", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_text", sa.Text(), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_premium_orders_user_id", "premium_orders", ["user_id"])
    op.create_index("ix_premium_orders_account_id", "premium_orders", ["account_id"])
    op.create_index("ix_premium_orders_status", "premium_orders", ["status"])


def downgrade() -> None:
    op.drop_table("premium_orders")
