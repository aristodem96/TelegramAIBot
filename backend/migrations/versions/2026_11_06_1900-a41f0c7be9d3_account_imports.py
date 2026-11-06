"""account imports

Revision ID: a41f0c7be9d3
Revises: 7c1d9e3a4b52
Create Date: 2026-11-06 19:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a41f0c7be9d3'
down_revision: Union[str, Sequence[str], None] = '7c1d9e3a4b52'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('account_import_batches',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('api_id', sa.Integer(), nullable=True),
    sa.Column('api_hash_enc', sa.Text(), nullable=True),
    sa.Column('proxy_enc', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_account_import_batches_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_account_import_batches'))
    )
    op.create_index(op.f('ix_account_import_batches_user_id'), 'account_import_batches', ['user_id'], unique=False)
    op.create_table('account_import_items',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('batch_id', sa.Integer(), nullable=False),
    sa.Column('filename', sa.String(length=255), nullable=False),
    sa.Column('has_json', sa.Boolean(), nullable=False),
    sa.Column('session_enc', sa.Text(), nullable=True),
    sa.Column('json_enc', sa.Text(), nullable=True),
    sa.Column('status', sa.Enum('pending', 'done', 'failed', name='importitemstatus', native_enum=False, length=32), nullable=False),
    sa.Column('account_id', sa.Integer(), nullable=True),
    sa.Column('error_code', sa.String(length=64), nullable=True),
    sa.Column('error_text', sa.Text(), nullable=True),
    sa.Column('done_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['account_id'], ['tg_accounts.id'], name=op.f('fk_account_import_items_account_id_tg_accounts'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['batch_id'], ['account_import_batches.id'], name=op.f('fk_account_import_items_batch_id_account_import_batches'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_account_import_items'))
    )
    op.create_index(op.f('ix_account_import_items_batch_id'), 'account_import_items', ['batch_id'], unique=False)
    op.create_index('ix_account_import_items_status_created', 'account_import_items', ['status', 'created_at'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_account_import_items_status_created', table_name='account_import_items')
    op.drop_index(op.f('ix_account_import_items_batch_id'), table_name='account_import_items')
    op.drop_table('account_import_items')
    op.drop_index(op.f('ix_account_import_batches_user_id'), table_name='account_import_batches')
    op.drop_table('account_import_batches')
