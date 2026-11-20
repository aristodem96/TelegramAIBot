"""account note

Revision ID: f4c6e8a0b2d5
Revises: e3b5d7f9a1c4
Create Date: 2026-11-21 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f4c6e8a0b2d5'
down_revision: Union[str, Sequence[str], None] = 'e3b5d7f9a1c4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('tg_accounts', sa.Column('note', sa.String(length=500), nullable=True))


def downgrade() -> None:
    op.drop_column('tg_accounts', 'note')
