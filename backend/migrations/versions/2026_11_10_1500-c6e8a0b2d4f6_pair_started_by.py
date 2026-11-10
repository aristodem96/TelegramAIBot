"""interaction pair started by

Revision ID: c6e8a0b2d4f6
Revises: e2140337ce2e
Create Date: 2026-11-10 15:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c6e8a0b2d4f6'
down_revision: Union[str, Sequence[str], None] = 'e2140337ce2e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Who wrote the first message of a dialog: the per-account limit of new dialogs counts only dialogs the account
    started (it counted every dialog the account took part in, in any group, so new groups stalled). Existing dialogs
    get it from their first message; dialogs without messages stay empty (not counted)."""
    op.add_column('interaction_pairs', sa.Column('started_by', sa.Integer(), nullable=True))
    op.create_foreign_key(op.f('fk_interaction_pairs_started_by_tg_accounts'), 'interaction_pairs', 'tg_accounts',
                          ['started_by'], ['id'], ondelete='SET NULL')
    op.create_index(op.f('ix_interaction_pairs_started_by'), 'interaction_pairs', ['started_by'], unique=False)
    op.execute(
        """
        UPDATE interaction_pairs AS p SET started_by = (
            SELECT m.sender_account_id FROM interaction_messages AS m WHERE m.pair_id = p.id ORDER BY m.id LIMIT 1
        )
        """
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_interaction_pairs_started_by'), table_name='interaction_pairs')
    op.drop_constraint(op.f('fk_interaction_pairs_started_by_tg_accounts'), 'interaction_pairs', type_='foreignkey')
    op.drop_column('interaction_pairs', 'started_by')
