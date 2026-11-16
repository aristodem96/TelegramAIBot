"""email verified

Revision ID: d6a8c0e2f4b6
Revises: c5f7b9d1e3a5
Create Date: 2026-11-16 16:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd6a8c0e2f4b6'
down_revision: Union[str, Sequence[str], None] = 'c5f7b9d1e3a5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: when the e-mail was confirmed (ADR-053); everyone registered before counts as confirmed."""
    op.add_column('users', sa.Column('email_verified_at', sa.DateTime(timezone=True), nullable=True))
    op.execute('UPDATE users SET email_verified_at = created_at')


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('users', 'email_verified_at')
