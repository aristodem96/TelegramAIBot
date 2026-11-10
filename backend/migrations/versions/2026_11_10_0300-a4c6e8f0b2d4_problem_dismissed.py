"""problem dismissed

Revision ID: a4c6e8f0b2d4
Revises: fb2acd1e1b1f
Create Date: 2026-11-10 03:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a4c6e8f0b2d4'
down_revision: Union[str, Sequence[str], None] = 'fb2acd1e1b1f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """The user hid an open problem (ADR-025, owner's decision 2026-11-10): it stays open, but is not shown."""
    op.add_column('problems', sa.Column('dismissed_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column('problems', 'dismissed_at')
