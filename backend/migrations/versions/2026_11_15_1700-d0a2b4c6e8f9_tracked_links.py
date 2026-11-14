"""tracked links of the owner's advertising: links, visits, the link a user signed up through

Revision ID: d0a2b4c6e8f9
Revises: c9f1a3b5d7e8
Create Date: 2026-11-15 17:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d0a2b4c6e8f9"
down_revision: Union[str, Sequence[str], None] = "c9f1a3b5d7e8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "tracked_links",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(16), nullable=False, unique=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("target", sa.String(200), nullable=False, server_default="/"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "link_visits",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("link_id", sa.Integer(), sa.ForeignKey("tracked_links.id", ondelete="CASCADE"), nullable=False),
        sa.Column("visited_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("visitor", sa.String(32), nullable=False),
        sa.Column("is_bot", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("device", sa.String(16), nullable=False, server_default="other"),
        sa.Column("browser", sa.String(24), nullable=False, server_default="other"),
        sa.Column("os", sa.String(24), nullable=False, server_default="other"),
        sa.Column("language", sa.String(8), nullable=True),
        sa.Column("country", sa.String(2), nullable=True),
        sa.Column("referrer", sa.String(120), nullable=True),
        sa.Column("user_agent", sa.String(255), nullable=True),
        sa.Column("new_visitor", sa.Boolean(), nullable=False, server_default="true"),
    )
    op.create_index("ix_link_visits_link_time", "link_visits", ["link_id", "visited_at"])
    op.add_column("users", sa.Column("signup_link_id", sa.Integer(), sa.ForeignKey("tracked_links.id", ondelete="SET NULL"), nullable=True))
    op.create_index("ix_users_signup_link_id", "users", ["signup_link_id"])


def downgrade() -> None:
    op.drop_index("ix_users_signup_link_id", table_name="users")
    op.drop_column("users", "signup_link_id")
    op.drop_table("link_visits")
    op.drop_table("tracked_links")
