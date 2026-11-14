"""private messages to a list of recipients: campaign flag, recipients, account limits, plan limit (ADR-044)

Revision ID: a7d9e1f3b5c6
Revises: f6c8d0e2a4b5
Create Date: 2026-11-15 09:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a7d9e1f3b5c6"
down_revision: Union[str, Sequence[str], None] = "f6c8d0e2a4b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("campaigns", sa.Column("direct_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("campaigns", sa.Column("recipients_total", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("tg_accounts", sa.Column("max_direct_per_hour", sa.Integer(), nullable=True))
    op.add_column("tg_accounts", sa.Column("max_direct_per_day", sa.Integer(), nullable=True))
    op.add_column("plans", sa.Column("max_direct_per_day", sa.Integer(), nullable=True))
    # 30 / 150 / 500 private messages a day (start / pro / business); edited in the admin area
    op.execute("UPDATE plans SET max_direct_per_day = 30 WHERE code = 'start'")
    op.execute("UPDATE plans SET max_direct_per_day = 150 WHERE code = 'pro'")
    op.execute("UPDATE plans SET max_direct_per_day = 500 WHERE code = 'business'")

    op.create_table(
        "campaign_recipients",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("value", sa.String(64), nullable=False),
        sa.Column("raw", sa.String(128), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("tg_accounts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("post_id", sa.Integer(), sa.ForeignKey("posts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tg_user_id", sa.BigInteger(), nullable=True),
        sa.Column("tg_message_id", sa.BigInteger(), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_text", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("campaign_id", "kind", "value"),
    )
    op.create_index("ix_campaign_recipients_campaign_id", "campaign_recipients", ["campaign_id"])
    op.create_index("ix_campaign_recipients_status", "campaign_recipients", ["status"])
    op.create_index("ix_campaign_recipients_account_id", "campaign_recipients", ["account_id"])
    op.create_index("ix_campaign_recipients_status_scheduled", "campaign_recipients", ["status", "scheduled_at"])


def downgrade() -> None:
    op.drop_table("campaign_recipients")
    op.drop_column("plans", "max_direct_per_day")
    op.drop_column("tg_accounts", "max_direct_per_day")
    op.drop_column("tg_accounts", "max_direct_per_hour")
    op.drop_column("campaigns", "recipients_total")
    op.drop_column("campaigns", "direct_enabled")
