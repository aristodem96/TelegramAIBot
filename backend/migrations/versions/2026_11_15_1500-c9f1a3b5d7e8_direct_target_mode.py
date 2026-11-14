"""private messages are a target mode of their own, not a flag next to groups (ADR-044)

Revision ID: c9f1a3b5d7e8
Revises: b8e0f2a4c6d7
Create Date: 2026-11-15 15:00:00
"""

from typing import Sequence, Union

from alembic import op

revision: str = "c9f1a3b5d7e8"
down_revision: Union[str, Sequence[str], None] = "b8e0f2a4c6d7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # A campaign that wrote to people (with or without chats) is now a "private messages" campaign; its chats stay in
    # the table but are not used in that mode.
    op.execute("UPDATE campaigns SET target_mode = 'direct' WHERE direct_enabled")


def downgrade() -> None:
    op.execute("UPDATE campaigns SET target_mode = 'groups' WHERE target_mode = 'direct'")
