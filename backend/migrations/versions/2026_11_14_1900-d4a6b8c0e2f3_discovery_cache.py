"""topic search: a fresh search flag (the cache is not read), ADR-042

Revision ID: d4a6b8c0e2f3
Revises: c3f5a7b9d1e2
Create Date: 2026-11-14 19:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d4a6b8c0e2f3"
down_revision: Union[str, Sequence[str], None] = "c3f5a7b9d1e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("discovery_searches", sa.Column("use_cache", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    op.drop_column("discovery_searches", "use_cache")
