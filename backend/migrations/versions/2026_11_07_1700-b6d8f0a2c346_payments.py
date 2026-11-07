"""payments

Revision ID: b6d8f0a2c346
Revises: a3c5e7f9b124
Create Date: 2026-11-07 17:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b6d8f0a2c346'
down_revision: Union[str, Sequence[str], None] = 'a3c5e7f9b124'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: CryptoBot payments (ADR-026)."""
    op.create_table(
        'payments',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('plan_id', sa.Integer(), sa.ForeignKey('plans.id'), nullable=False),
        sa.Column('amount', sa.Numeric(10, 2), nullable=False),
        sa.Column('currency', sa.String(8), nullable=False, server_default='USDT'),
        sa.Column('status', sa.String(32), nullable=False, server_default='pending'),
        sa.Column('invoice_id', sa.BigInteger(), unique=True),
        sa.Column('pay_url', sa.Text()),
        sa.Column('expires_at', sa.DateTime(timezone=True)),
        sa.Column('paid_at', sa.DateTime(timezone=True)),
        sa.Column('applied_until', sa.DateTime(timezone=True)),
        sa.Column('credited_days', sa.Numeric(8, 2)),
        sa.Column('raw', sa.JSON()),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_payments_user_created', 'payments', ['user_id', 'created_at'])
    op.create_index('ix_payments_status', 'payments', ['status'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('payments')
