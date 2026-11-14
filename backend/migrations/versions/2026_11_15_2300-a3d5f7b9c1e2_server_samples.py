"""samples of the server load for the owner's admin tab and the capacity alerts

Revision ID: a3d5f7b9c1e2
Revises: f2c4d6e8a0b1
Create Date: 2026-11-15 23:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a3d5f7b9c1e2"
down_revision: Union[str, Sequence[str], None] = "f2c4d6e8a0b1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "server_samples",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("taken_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("disk_total", sa.BigInteger(), nullable=False),
        sa.Column("disk_used", sa.BigInteger(), nullable=False),
        sa.Column("mem_total", sa.BigInteger(), nullable=True),
        sa.Column("mem_available", sa.BigInteger(), nullable=True),
        sa.Column("swap_total", sa.BigInteger(), nullable=True),
        sa.Column("swap_used", sa.BigInteger(), nullable=True),
        sa.Column("load1", sa.Float(), nullable=True),
        sa.Column("load15", sa.Float(), nullable=True),
        sa.Column("cpus", sa.Integer(), nullable=True),
        sa.Column("db_bytes", sa.BigInteger(), nullable=True),
        sa.Column("redis_bytes", sa.BigInteger(), nullable=True),
        sa.Column("accounts_active", sa.Integer(), nullable=True),
    )
    op.create_index("ix_server_samples_taken_at", "server_samples", ["taken_at"])


def downgrade() -> None:
    op.drop_table("server_samples")
