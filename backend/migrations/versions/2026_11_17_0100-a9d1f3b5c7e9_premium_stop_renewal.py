"""premium stop renewal

Revision ID: a9d1f3b5c7e9
Revises: f8c0e2a4b6d8
Create Date: 2026-11-17 01:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a9d1f3b5c7e9'
down_revision: Union[str, Sequence[str], None] = 'f8c0e2a4b6d8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: Premium's monthly renewal switched off after the payment (ADR-056)."""
    op.add_column('premium_orders', sa.Column('stop_renewal', sa.Boolean(), server_default='true', nullable=False))
    op.add_column('premium_orders', sa.Column('renewal', sa.String(16), nullable=True))
    op.add_column('premium_orders', sa.Column('renewal_note', sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('premium_orders', 'renewal_note')
    op.drop_column('premium_orders', 'renewal')
    op.drop_column('premium_orders', 'stop_renewal')
