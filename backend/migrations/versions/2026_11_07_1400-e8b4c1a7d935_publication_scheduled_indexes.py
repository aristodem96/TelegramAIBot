"""publication indexes for analytics

Revision ID: e8b4c1a7d935
Revises: d7a3f9c2b814
Create Date: 2026-11-07 14:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'e8b4c1a7d935'
down_revision: Union[str, Sequence[str], None] = 'd7a3f9c2b814'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: statistics by period read publications by (user | account, scheduled_at)."""
    op.create_index('ix_publications_user_scheduled', 'publications', ['user_id', 'scheduled_at'])
    op.create_index('ix_publications_account_scheduled', 'publications', ['account_id', 'scheduled_at'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_publications_account_scheduled', table_name='publications')
    op.drop_index('ix_publications_user_scheduled', table_name='publications')
