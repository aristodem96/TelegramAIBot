"""interaction browse

Revision ID: b5d7f9a1c3e5
Revises: a4c6e8f0b2d4
Create Date: 2026-11-10 04:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b5d7f9a1c3e5'
down_revision: Union[str, Sequence[str], None] = 'a4c6e8f0b2d4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Browsing by persona in account interaction (ADR-037): group settings (on by default, as before) and the AI's
    picks per account."""
    op.add_column('interaction_groups', sa.Column('browse_enabled', sa.Boolean(), server_default=sa.true(), nullable=False))
    op.add_column('interaction_groups', sa.Column(
        'browse_scope',
        sa.Enum('channels', 'groups', 'both', 'selected', name='activityscope', native_enum=False, length=32),
        server_default='both', nullable=False,
    ))
    op.add_column('interaction_groups', sa.Column('browse_reaction_chance', sa.Integer(), nullable=True))
    op.add_column('tg_accounts', sa.Column('browse_picks', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('tg_accounts', 'browse_picks')
    op.drop_column('interaction_groups', 'browse_reaction_chance')
    op.drop_column('interaction_groups', 'browse_scope')
    op.drop_column('interaction_groups', 'browse_enabled')
