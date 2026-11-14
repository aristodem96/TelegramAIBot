"""backup session of an account: a second auth key used when the main one dies (ADR-043)

Revision ID: f6c8d0e2a4b5
Revises: e5b7c9d1f3a4
Create Date: 2026-11-14 23:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f6c8d0e2a4b5"
down_revision: Union[str, Sequence[str], None] = "e5b7c9d1f3a4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("tg_accounts", sa.Column("backup_session_enc", sa.Text(), nullable=True))
    op.add_column("tg_accounts", sa.Column("backup_auth_hash", sa.BigInteger(), nullable=True))
    op.add_column("tg_accounts", sa.Column("backup_created_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("tg_accounts", sa.Column("backup_confirmed", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("tg_accounts", sa.Column("backup_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("tg_accounts", sa.Column("backup_error", sa.String(64), nullable=True))


def downgrade() -> None:
    for column in ("backup_error", "backup_checked_at", "backup_confirmed", "backup_created_at", "backup_auth_hash",
                   "backup_session_enc"):  # fmt: skip
        op.drop_column("tg_accounts", column)
