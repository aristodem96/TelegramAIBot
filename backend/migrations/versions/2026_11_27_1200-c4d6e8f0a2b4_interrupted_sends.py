"""interrupted sends (ADR-067)

Revision ID: c4d6e8f0a2b4
Revises: b3f1e2a4c5d6
Create Date: 2026-11-27 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c4d6e8f0a2b4'
down_revision: Union[str, Sequence[str], None] = 'b3f1e2a4c5d6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('publications', sa.Column('send_started_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('campaign_recipients', sa.Column('send_started_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('owner_task_items', sa.Column('send_started_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('owner_task_items', sa.Column('reply_to_post_id', sa.BigInteger(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('owner_task_items', 'reply_to_post_id')
    op.drop_column('owner_task_items', 'send_started_at')
    op.drop_column('campaign_recipients', 'send_started_at')
    op.drop_column('publications', 'send_started_at')
