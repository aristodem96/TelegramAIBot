"""campaign interval in seconds

Revision ID: d7a3f9c2b814
Revises: c5e8b2f19a07
Create Date: 2026-11-07 13:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd7a3f9c2b814'
down_revision: Union[str, Sequence[str], None] = 'c5e8b2f19a07'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: the interval is counted in seconds (the planner looks at campaigns every 30 s)."""
    op.alter_column('campaigns', 'interval_minutes', new_column_name='interval_seconds')
    op.execute('UPDATE campaigns SET interval_seconds = interval_seconds * 60 WHERE interval_seconds IS NOT NULL')


def downgrade() -> None:
    """Downgrade schema: seconds -> whole minutes (at least one)."""
    op.execute(
        'UPDATE campaigns SET interval_seconds = GREATEST(1, interval_seconds / 60) WHERE interval_seconds IS NOT NULL'
    )
    op.alter_column('campaigns', 'interval_seconds', new_column_name='interval_minutes')
