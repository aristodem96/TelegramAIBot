"""catalog

Revision ID: fb2acd1e1b1f
Revises: 0a8f7c308782
Create Date: 2026-11-09 11:27:52.092861

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'fb2acd1e1b1f'
down_revision: Union[str, Sequence[str], None] = '0a8f7c308782'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: the catalog of groups and folders, the plan flag that opens it (Business) (ADR-031)."""
    op.create_table('catalog_entries',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.Enum('group', 'channel', 'folder', 'unknown', name='catalogkind', native_enum=False, length=32), nullable=False),
    sa.Column('link', sa.String(length=255), nullable=False),
    sa.Column('title', sa.String(length=255), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('topic', sa.String(length=64), nullable=True),
    sa.Column('tags', sa.JSON(), nullable=False),
    sa.Column('members_count', sa.Integer(), nullable=True),
    sa.Column('tg_chat_id', sa.BigInteger(), nullable=True),
    sa.Column('chats', sa.JSON(), nullable=False),
    sa.Column('request_needed', sa.Boolean(), nullable=False),
    sa.Column('published', sa.Boolean(), nullable=False),
    sa.Column('needs_check', sa.Boolean(), nullable=False),
    sa.Column('check_error', sa.String(length=64), nullable=True),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_by', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_catalog_entries_created_by_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_catalog_entries')),
    sa.UniqueConstraint('link', name=op.f('uq_catalog_entries_link'))
    )
    op.create_index(op.f('ix_catalog_entries_published'), 'catalog_entries', ['published'], unique=False)
    op.create_index(op.f('ix_catalog_entries_tg_chat_id'), 'catalog_entries', ['tg_chat_id'], unique=False)
    op.create_index(op.f('ix_catalog_entries_topic'), 'catalog_entries', ['topic'], unique=False)
    op.add_column('join_items', sa.Column('catalog_entry_id', sa.Integer(), nullable=True))
    op.create_foreign_key(op.f('fk_join_items_catalog_entry_id_catalog_entries'), 'join_items', 'catalog_entries', ['catalog_entry_id'], ['id'], ondelete='SET NULL')
    op.add_column('join_tasks', sa.Column('hidden_links', sa.JSON(), nullable=True))
    op.add_column('plans', sa.Column('catalog', sa.Boolean(), server_default='false', nullable=False))
    op.execute("UPDATE plans SET catalog = true WHERE code = 'business'")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('plans', 'catalog')
    op.drop_column('join_tasks', 'hidden_links')
    op.drop_constraint(op.f('fk_join_items_catalog_entry_id_catalog_entries'), 'join_items', type_='foreignkey')
    op.drop_column('join_items', 'catalog_entry_id')
    op.drop_index(op.f('ix_catalog_entries_topic'), table_name='catalog_entries')
    op.drop_index(op.f('ix_catalog_entries_tg_chat_id'), table_name='catalog_entries')
    op.drop_index(op.f('ix_catalog_entries_published'), table_name='catalog_entries')
    op.drop_table('catalog_entries')
