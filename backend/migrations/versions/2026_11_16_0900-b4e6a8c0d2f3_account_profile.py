"""the account's profile as read from Telegram: last name, bio, number of photos and the small avatar

Revision ID: b4e6a8c0d2f3
Revises: a3d5f7b9c1e2
Create Date: 2026-11-16 09:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b4e6a8c0d2f3"
down_revision: Union[str, Sequence[str], None] = "a3d5f7b9c1e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("tg_accounts", sa.Column("last_name", sa.String(128), nullable=True))
    op.add_column("tg_accounts", sa.Column("bio", sa.Text(), nullable=True))
    op.add_column("tg_accounts", sa.Column("photo_count", sa.Integer(), nullable=True))
    op.add_column("tg_accounts", sa.Column("avatar", sa.LargeBinary(), nullable=True))
    op.add_column("tg_accounts", sa.Column("profile_read_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for column in ("profile_read_at", "avatar", "photo_count", "bio", "last_name"):
        op.drop_column("tg_accounts", column)
