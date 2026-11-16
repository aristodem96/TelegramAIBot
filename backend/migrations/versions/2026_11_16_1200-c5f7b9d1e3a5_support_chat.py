"""support chat

Revision ID: c5f7b9d1e3a5
Revises: b4e6a8c0d2f3
Create Date: 2026-11-16 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c5f7b9d1e3a5'
down_revision: Union[str, Sequence[str], None] = 'b4e6a8c0d2f3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: support conversations with the AI and the owner (ADR-052)."""
    op.create_table(
        'support_chats',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('guest_key_hash', sa.String(64), nullable=True),
        sa.Column('language', sa.String(8), nullable=False),
        sa.Column('page', sa.String(255), nullable=True),
        sa.Column('live', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('live_since', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_message_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('unread_user', sa.Integer(), server_default='0', nullable=False),
        sa.Column('unread_admin', sa.Integer(), server_default='0', nullable=False),
        sa.Column('ai_input_tokens', sa.Integer(), server_default='0', nullable=False),
        sa.Column('ai_output_tokens', sa.Integer(), server_default='0', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(
            ['user_id'], ['users.id'], name=op.f('fk_support_chats_user_id_users'), ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_support_chats')),
        sa.UniqueConstraint('user_id', name=op.f('uq_support_chats_user_id')),
        sa.UniqueConstraint('guest_key_hash', name=op.f('uq_support_chats_guest_key_hash')),
    )
    op.create_index(op.f('ix_support_chats_last_message_at'), 'support_chats', ['last_message_at'])
    op.create_table(
        'support_messages',
        sa.Column('id', sa.BigInteger(), nullable=False),
        sa.Column('chat_id', sa.Integer(), nullable=False),
        sa.Column('sender', sa.String(8), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('author_id', sa.Integer(), nullable=True),
        sa.Column('tg_message_id', sa.BigInteger(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(
            ['chat_id'], ['support_chats.id'], name=op.f('fk_support_messages_chat_id_support_chats'),
            ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['author_id'], ['users.id'], name=op.f('fk_support_messages_author_id_users'), ondelete='SET NULL'
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_support_messages')),
    )
    op.create_index(op.f('ix_support_messages_chat_id'), 'support_messages', ['chat_id'])
    op.create_index(op.f('ix_support_messages_tg_message_id'), 'support_messages', ['tg_message_id'])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_support_messages_tg_message_id'), table_name='support_messages')
    op.drop_index(op.f('ix_support_messages_chat_id'), table_name='support_messages')
    op.drop_table('support_messages')
    op.drop_index(op.f('ix_support_chats_last_message_at'), table_name='support_chats')
    op.drop_table('support_chats')
