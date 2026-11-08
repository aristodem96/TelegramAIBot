"""user limit overrides and restrictions

Revision ID: c7e9a1b3d5f7
Revises: b6d8f0a2c346
Create Date: 2026-11-08 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c7e9a1b3d5f7'
down_revision: Union[str, Sequence[str], None] = 'b6d8f0a2c346'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: per-user limits and forbidden features set by admins (ADR-027)."""
    op.add_column('users', sa.Column('limit_overrides', sa.JSON()))
    op.add_column('users', sa.Column('restrictions', sa.JSON()))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('users', 'restrictions')
    op.drop_column('users', 'limit_overrides')
