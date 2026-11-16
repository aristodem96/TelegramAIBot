"""backup always

Revision ID: f8c0e2a4b6d8
Revises: e7b9d1f3a5c7
Create Date: 2026-11-16 23:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f8c0e2a4b6d8'
down_revision: Union[str, Sequence[str], None] = 'e7b9d1f3a5c7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: the backup session made and kept by the service, Premium through it (ADR-055)."""
    op.add_column('tg_accounts', sa.Column('backup_api_id', sa.Integer(), nullable=True))
    op.add_column('tg_accounts', sa.Column('backup_due_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('tg_accounts', sa.Column('pay_via_backup', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('premium_orders', sa.Column('via_backup', sa.Boolean(), server_default='false', nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('premium_orders', 'via_backup')
    op.drop_column('tg_accounts', 'pay_via_backup')
    op.drop_column('tg_accounts', 'backup_due_at')
    op.drop_column('tg_accounts', 'backup_api_id')
