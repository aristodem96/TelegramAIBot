"""topic group search: searches, candidates, collections and the plans' search limits (ADR-042)

Revision ID: c3f5a7b9d1e2
Revises: b2e4f6a8c0d1
Create Date: 2026-11-14 15:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c3f5a7b9d1e2"
down_revision: Union[str, Sequence[str], None] = "b2e4f6a8c0d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("plans", sa.Column("max_searches_per_day", sa.Integer(), nullable=True))
    op.add_column("plans", sa.Column("max_search_results", sa.Integer(), nullable=True))
    # 5 / 20 / unlimited searches a day; 30 / 100 / 300 groups in a result (start / pro / business)
    op.execute("UPDATE plans SET max_searches_per_day = 5, max_search_results = 30 WHERE code = 'start'")
    op.execute("UPDATE plans SET max_searches_per_day = 20, max_search_results = 100 WHERE code = 'pro'")
    op.execute("UPDATE plans SET max_searches_per_day = NULL, max_search_results = 300 WHERE code = 'business'")

    op.create_table(
        "discovery_searches",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("tg_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("topic", sa.String(200), nullable=False),
        sa.Column("min_members", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("results_limit", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("stage", sa.String(24), nullable=False, server_default="queued"),
        sa.Column("progress_done", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("progress_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("language", sa.String(16), nullable=True),
        sa.Column("queries", sa.JSON(), nullable=False),
        sa.Column("found_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_text", sa.Text(), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_discovery_searches_user_id", "discovery_searches", ["user_id"])

    op.create_table(
        "discovery_candidates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("search_id", sa.Integer(), sa.ForeignKey("discovery_searches.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tg_chat_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.String(64), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("members_count", sa.Integer(), nullable=True),
        sa.Column("slowmode", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("channel_title", sa.String(255), nullable=True),
        sa.Column("channel_username", sa.String(64), nullable=True),
        sa.Column("relevance", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("score", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("measured", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sample_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("messages_24h", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("messages_7d", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("authors", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("bot_share", sa.Float(), nullable=False, server_default="0"),
        sa.Column("link_share", sa.Float(), nullable=False, server_default="0"),
        sa.UniqueConstraint("search_id", "tg_chat_id"),
    )
    op.create_index("ix_discovery_candidates_search_id", "discovery_candidates", ["search_id"])
    op.create_index("ix_discovery_candidates_tg_chat_id", "discovery_candidates", ["tg_chat_id"])

    op.create_table(
        "group_collections",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("search_id", sa.Integer(), sa.ForeignKey("discovery_searches.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title", sa.String(128), nullable=False, server_default=""),
        sa.Column("topic", sa.String(200), nullable=False),
        sa.Column("language", sa.String(16), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("lead_account_id", sa.Integer(), sa.ForeignKey("tg_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("account_ids", sa.JSON(), nullable=False),
        sa.Column("chats", sa.JSON(), nullable=False),
        sa.Column("chat_ids", sa.JSON(), nullable=False),
        sa.Column("folders", sa.JSON(), nullable=False),
        sa.Column("join_task_id", sa.Integer(), sa.ForeignKey("join_tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("share_task_id", sa.Integer(), sa.ForeignKey("join_tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_text", sa.Text(), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_group_collections_user_id", "group_collections", ["user_id"])


def downgrade() -> None:
    op.drop_table("group_collections")
    op.drop_table("discovery_candidates")
    op.drop_table("discovery_searches")
    op.drop_column("plans", "max_search_results")
    op.drop_column("plans", "max_searches_per_day")
