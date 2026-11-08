"""premium term

Revision ID: b4d6f8a0c2e3
Revises: a3c5e7f9b1d2
Create Date: 2026-11-08 23:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b4d6f8a0c2e3'
down_revision: Union[str, Sequence[str], None] = 'a3c5e7f9b1d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: when the service saw Premium appear and when it ends (ADR-034)."""
    op.add_column('tg_accounts', sa.Column('premium_since', sa.DateTime(timezone=True)))
    op.add_column('tg_accounts', sa.Column('premium_until', sa.DateTime(timezone=True)))
    op.create_index('ix_tg_accounts_premium_until', 'tg_accounts', ['premium_until'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_tg_accounts_premium_until', table_name='tg_accounts')
    op.drop_column('tg_accounts', 'premium_until')
    op.drop_column('tg_accounts', 'premium_since')
