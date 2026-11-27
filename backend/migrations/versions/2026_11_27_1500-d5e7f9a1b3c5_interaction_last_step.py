"""interaction last step

Revision ID: d5e7f9a1b3c5
Revises: c4d6e8f0a2b4
Create Date: 2026-11-27 15:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd5e7f9a1b3c5'
down_revision: Union[str, Sequence[str], None] = 'c4d6e8f0a2b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('interaction_members', sa.Column('last_step_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('interaction_members', sa.Column('last_step', sa.String(length=32), nullable=True))
    op.add_column('interaction_members', sa.Column('last_step_note', sa.String(length=200), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('interaction_members', 'last_step_note')
    op.drop_column('interaction_members', 'last_step')
    op.drop_column('interaction_members', 'last_step_at')
