"""campaign dues: chats waiting for their send in the current round (ADR-040)

Revision ID: a1d3e5f7b9c2
Revises: f0c79c10e145
Create Date: 2026-11-11 14:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a1d3e5f7b9c2"
down_revision: Union[str, Sequence[str], None] = "f0c79c10e145"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "campaign_dues",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chat_id", sa.Integer(), sa.ForeignKey("chats.id", ondelete="CASCADE"), nullable=False),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("tg_accounts.id", ondelete="CASCADE"), nullable=True),
        sa.Column("post_id", sa.Integer(), sa.ForeignKey("posts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("due_since", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("campaign_id", "chat_id", "account_id", postgresql_nulls_not_distinct=True),
    )
    op.create_index("ix_campaign_dues_campaign_id", "campaign_dues", ["campaign_id"])


def downgrade() -> None:
    op.drop_index("ix_campaign_dues_campaign_id", table_name="campaign_dues")
    op.drop_table("campaign_dues")
