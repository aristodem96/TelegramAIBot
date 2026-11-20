"""discovery dropped groups

Revision ID: e3b5d7f9a1c4
Revises: d2a4c6e8f0b3
Create Date: 2026-11-20 13:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e3b5d7f9a1c4'
down_revision: Union[str, Sequence[str], None] = 'd2a4c6e8f0b3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('discovery_searches', sa.Column('rejected', sa.JSON(), nullable=True))
    op.add_column('discovery_searches', sa.Column('over_limit', sa.Integer(), server_default='0', nullable=False))
    op.add_column('discovery_candidates', sa.Column('hidden_reason', sa.String(length=16), nullable=True))


def downgrade() -> None:
    op.drop_column('discovery_candidates', 'hidden_reason')
    op.drop_column('discovery_searches', 'over_limit')
    op.drop_column('discovery_searches', 'rejected')
