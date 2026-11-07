"""problems

Revision ID: f1a9d3c6b072
Revises: e8b4c1a7d935
Create Date: 2026-11-07 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f1a9d3c6b072'
down_revision: Union[str, Sequence[str], None] = 'e8b4c1a7d935'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: automatic problems (ADR-025)."""
    op.create_table(
        'problems',
        sa.Column('id', sa.BigInteger(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('key', sa.String(96), nullable=False),
        sa.Column('type', sa.String(32), nullable=False),
        sa.Column('severity', sa.String(32), nullable=False),
        sa.Column('account_id', sa.Integer()),
        sa.Column('chat_id', sa.Integer()),
        sa.Column('campaign_id', sa.Integer()),
        sa.Column('details', sa.JSON()),
        sa.Column('opened_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('resolved_at', sa.DateTime(timezone=True)),
        sa.Column('resolution', sa.String(16)),
    )
    op.create_index('uq_problems_open_key', 'problems', ['key'], unique=True, postgresql_where=sa.text('resolved_at IS NULL'))
    op.create_index('ix_problems_user_open', 'problems', ['user_id', 'resolved_at'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('problems')
