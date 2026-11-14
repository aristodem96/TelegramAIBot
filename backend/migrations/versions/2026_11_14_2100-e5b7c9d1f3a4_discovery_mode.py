"""topic search: two modes, precise and broad (ADR-042)

Revision ID: e5b7c9d1f3a4
Revises: d4a6b8c0e2f3
Create Date: 2026-11-14 21:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e5b7c9d1f3a4"
down_revision: Union[str, Sequence[str], None] = "d4a6b8c0e2f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("discovery_searches", sa.Column("mode", sa.String(32), nullable=False, server_default="broad"))


def downgrade() -> None:
    op.drop_column("discovery_searches", "mode")
