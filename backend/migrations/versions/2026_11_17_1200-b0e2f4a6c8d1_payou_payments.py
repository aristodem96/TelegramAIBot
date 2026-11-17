"""payou payments

Revision ID: b0e2f4a6c8d1
Revises: a9d1f3b5c7e9
Create Date: 2026-11-17 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b0e2f4a6c8d1'
down_revision: Union[str, Sequence[str], None] = 'a9d1f3b5c7e9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: card payments in UAH / RUB through Payou (ADR-057)."""
    op.add_column('plans', sa.Column('price_uah', sa.Numeric(10, 2), nullable=True))
    op.add_column('plans', sa.Column('price_rub', sa.Numeric(10, 2), nullable=True))
    op.add_column('payments', sa.Column('amount_usdt', sa.Numeric(10, 2), nullable=True))
    op.add_column('payments', sa.Column('provider', sa.String(16), server_default='cryptobot', nullable=False))
    op.add_column('payments', sa.Column('method', sa.String(32), nullable=True))
    op.add_column('payments', sa.Column('external_id', sa.String(64), nullable=True))
    # Every payment so far is a CryptoBot invoice in USDT.
    op.execute("UPDATE payments SET amount_usdt = amount")
    op.create_index('ix_payments_provider_status', 'payments', ['provider', 'status'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_payments_provider_status', table_name='payments')
    op.drop_column('payments', 'external_id')
    op.drop_column('payments', 'method')
    op.drop_column('payments', 'provider')
    op.drop_column('payments', 'amount_usdt')
    op.drop_column('plans', 'price_rub')
    op.drop_column('plans', 'price_uah')
