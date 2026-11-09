"""owner tasks

Revision ID: 0a8f7c308782
Revises: c5e7a9b1d3f4
Create Date: 2026-11-09 02:23:54.150299

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0a8f7c308782'
down_revision: Union[str, Sequence[str], None] = 'c5e7a9b1d3f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: global tasks of the service owner (ADR-036)."""
    op.create_table('owner_tasks',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('created_by', sa.Integer(), nullable=True),
    sa.Column('title', sa.String(length=255), nullable=False),
    sa.Column('status', sa.Enum('active', 'paused', 'stopped', 'done', name='ownertaskstatus', native_enum=False, length=32), nullable=False),
    sa.Column('target_kind', sa.Enum('chat', 'comments', 'user', name='ownertargetkind', native_enum=False, length=32), nullable=False),
    sa.Column('target', sa.String(length=255), nullable=False),
    sa.Column('auto_join', sa.Boolean(), nullable=False),
    sa.Column('executors', sa.JSON(), nullable=False),
    sa.Column('content_kind', sa.Enum('ai', 'post', name='ownercontentkind', native_enum=False, length=32), nullable=False),
    sa.Column('post_id', sa.Integer(), nullable=True),
    sa.Column('ai_task', sa.Text(), nullable=True),
    sa.Column('ai_tone', sa.String(length=64), nullable=True),
    sa.Column('ai_language', sa.String(length=64), nullable=True),
    sa.Column('ai_length', sa.String(length=16), nullable=True),
    sa.Column('schedule_kind', sa.Enum('once', 'daily', 'interval', name='ownerschedulekind', native_enum=False, length=32), nullable=False),
    sa.Column('start_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('daily_time', sa.String(length=5), nullable=True),
    sa.Column('interval_minutes', sa.Integer(), nullable=True),
    sa.Column('window_from', sa.Integer(), nullable=True),
    sa.Column('window_to', sa.Integer(), nullable=True),
    sa.Column('ends_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('timezone', sa.String(length=64), nullable=False),
    sa.Column('delay_min', sa.Integer(), nullable=False),
    sa.Column('delay_max', sa.Integer(), nullable=False),
    sa.Column('next_run_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_run_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('runs_count', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_owner_tasks_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['post_id'], ['posts.id'], name=op.f('fk_owner_tasks_post_id_posts'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_owner_tasks'))
    )
    op.create_index(op.f('ix_owner_tasks_next_run_at'), 'owner_tasks', ['next_run_at'], unique=False)
    op.create_index(op.f('ix_owner_tasks_status'), 'owner_tasks', ['status'], unique=False)
    op.create_table('owner_task_runs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('task_id', sa.Integer(), nullable=False),
    sa.Column('status', sa.Enum('preparing', 'running', 'done', 'stopped', name='ownerrunstatus', native_enum=False, length=32), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['task_id'], ['owner_tasks.id'], name=op.f('fk_owner_task_runs_task_id_owner_tasks'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_owner_task_runs'))
    )
    op.create_index(op.f('ix_owner_task_runs_task_id'), 'owner_task_runs', ['task_id'], unique=False)
    op.create_table('owner_task_items',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('run_id', sa.Integer(), nullable=False),
    sa.Column('task_id', sa.Integer(), nullable=False),
    sa.Column('account_id', sa.Integer(), nullable=False),
    sa.Column('status', sa.Enum('waiting', 'pending', 'retry', 'sent', 'failed', 'skipped', name='owneritemstatus', native_enum=False, length=32), nullable=False),
    sa.Column('offset_seconds', sa.Integer(), nullable=False),
    sa.Column('scheduled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('text', sa.Text(), nullable=True),
    sa.Column('entities', sa.JSON(), nullable=True),
    sa.Column('joined', sa.Boolean(), nullable=False),
    sa.Column('tg_message_id', sa.BigInteger(), nullable=True),
    sa.Column('message_link', sa.String(length=255), nullable=True),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error_code', sa.String(length=64), nullable=True),
    sa.Column('error_text', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['account_id'], ['tg_accounts.id'], name=op.f('fk_owner_task_items_account_id_tg_accounts'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['run_id'], ['owner_task_runs.id'], name=op.f('fk_owner_task_items_run_id_owner_task_runs'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['task_id'], ['owner_tasks.id'], name=op.f('fk_owner_task_items_task_id_owner_tasks'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_owner_task_items'))
    )
    op.create_index(op.f('ix_owner_task_items_account_id'), 'owner_task_items', ['account_id'], unique=False)
    op.create_index(op.f('ix_owner_task_items_run_id'), 'owner_task_items', ['run_id'], unique=False)
    op.create_index('ix_owner_task_items_status_scheduled', 'owner_task_items', ['status', 'scheduled_at'], unique=False)
    op.create_index(op.f('ix_owner_task_items_task_id'), 'owner_task_items', ['task_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_owner_task_items_task_id'), table_name='owner_task_items')
    op.drop_index('ix_owner_task_items_status_scheduled', table_name='owner_task_items')
    op.drop_index(op.f('ix_owner_task_items_run_id'), table_name='owner_task_items')
    op.drop_index(op.f('ix_owner_task_items_account_id'), table_name='owner_task_items')
    op.drop_table('owner_task_items')
    op.drop_index(op.f('ix_owner_task_runs_task_id'), table_name='owner_task_runs')
    op.drop_table('owner_task_runs')
    op.drop_index(op.f('ix_owner_tasks_status'), table_name='owner_tasks')
    op.drop_index(op.f('ix_owner_tasks_next_run_at'), table_name='owner_tasks')
    op.drop_table('owner_tasks')
