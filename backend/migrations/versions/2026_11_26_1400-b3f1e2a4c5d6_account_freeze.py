"""account freeze (ADR-065)

Revision ID: b3f1e2a4c5d6
Revises: 9d7173f19333
Create Date: 2026-11-26 14:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b3f1e2a4c5d6'
down_revision: Union[str, Sequence[str], None] = '9d7173f19333'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('tg_accounts', sa.Column('frozen_since', sa.DateTime(timezone=True), nullable=True))
    op.add_column('tg_accounts', sa.Column('frozen_until', sa.DateTime(timezone=True), nullable=True))
    op.add_column('tg_accounts', sa.Column('freeze_appeal_url', sa.String(length=255), nullable=True))
    op.add_column('tg_accounts', sa.Column('freeze_checked_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('tg_accounts', 'freeze_checked_at')
    op.drop_column('tg_accounts', 'freeze_appeal_url')
    op.drop_column('tg_accounts', 'frozen_until')
    op.drop_column('tg_accounts', 'frozen_since')
