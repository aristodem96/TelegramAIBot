"""discovery channels

Revision ID: a5d7f9b1c3e6
Revises: f4c6e8a0b2d5
Create Date: 2026-11-21 13:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a5d7f9b1c3e6'
down_revision: Union[str, Sequence[str], None] = 'f4c6e8a0b2d5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('discovery_searches', sa.Column('kind', sa.String(length=16), server_default='chats', nullable=False))
    op.add_column('discovery_candidates', sa.Column('is_channel', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('discovery_candidates', sa.Column('channel_tg_id', sa.BigInteger(), nullable=True))
    op.add_column('discovery_candidates', sa.Column('avg_views', sa.Integer(), server_default='0', nullable=False))
    op.add_column('discovery_candidates', sa.Column('avg_comments', sa.Float(), server_default='0', nullable=False))


def downgrade() -> None:
    op.drop_column('discovery_candidates', 'avg_comments')
    op.drop_column('discovery_candidates', 'avg_views')
    op.drop_column('discovery_candidates', 'channel_tg_id')
    op.drop_column('discovery_candidates', 'is_channel')
    op.drop_column('discovery_searches', 'kind')
