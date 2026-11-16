"""traffic sources

Revision ID: e7b9d1f3a5c7
Revises: d6a8c0e2f4b6
Create Date: 2026-11-16 20:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e7b9d1f3a5c7'
down_revision: Union[str, Sequence[str], None] = 'd6a8c0e2f4b6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: where users came from (UTM, first and last touch) and what a placement cost (ADR-054)."""
    op.add_column('users', sa.Column('signup_source', sa.JSON(), nullable=True))
    op.add_column('users', sa.Column('first_source', sa.JSON(), nullable=True))
    op.add_column('tracked_links', sa.Column('cost', sa.Numeric(10, 2), nullable=True))
    op.add_column('tracked_links', sa.Column('cost_currency', sa.String(3), server_default='UAH', nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('tracked_links', 'cost_currency')
    op.drop_column('tracked_links', 'cost')
    op.drop_column('users', 'first_source')
    op.drop_column('users', 'signup_source')
