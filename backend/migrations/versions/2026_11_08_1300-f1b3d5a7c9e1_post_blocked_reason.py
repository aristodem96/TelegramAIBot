"""post blocked reason

Revision ID: f1b3d5a7c9e1
Revises: e9a1c3d5f7b9
Create Date: 2026-11-08 13:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f1b3d5a7c9e1'
down_revision: Union[str, Sequence[str], None] = 'e9a1c3d5f7b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: why and when a post was blocked by moderation."""
    op.add_column('posts', sa.Column('blocked_reason', sa.String(500)))
    op.add_column('posts', sa.Column('blocked_at', sa.DateTime(timezone=True)))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('posts', 'blocked_at')
    op.drop_column('posts', 'blocked_reason')
