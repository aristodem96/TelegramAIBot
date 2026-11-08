"""stop words

Revision ID: e9a1c3d5f7b9
Revises: d8f0b2c4e6a8
Create Date: 2026-11-08 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e9a1c3d5f7b9'
down_revision: Union[str, Sequence[str], None] = 'd8f0b2c4e6a8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: global list of stop words and forbidden domains (ADR-027)."""
    op.create_table(
        'stop_words',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('kind', sa.String(32), nullable=False),
        sa.Column('pattern', sa.String(255), nullable=False),
        sa.Column('note', sa.String(255)),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('kind', 'pattern', name='uq_stop_words_kind'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('stop_words')
