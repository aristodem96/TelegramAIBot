"""a collection can add its groups to an existing folder of the lead account (ADR-042)

Revision ID: e1b3c5d7f9a0
Revises: d0a2b4c6e8f9
Create Date: 2026-11-15 19:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e1b3c5d7f9a0"
down_revision: Union[str, Sequence[str], None] = "d0a2b4c6e8f9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "group_collections",
        sa.Column("target_folder_id", sa.Integer(), sa.ForeignKey("account_folders.id", ondelete="SET NULL"), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("group_collections", "target_folder_id")
