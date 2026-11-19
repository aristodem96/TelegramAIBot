"""plan terms

Revision ID: c1f3a5b7d9e2
Revises: b0e2f4a6c8d1
Create Date: 2026-11-19 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c1f3a5b7d9e2'
down_revision: Union[str, Sequence[str], None] = 'b0e2f4a6c8d1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The owner's prices (ADR-058), USD: (plan code, days, price).
TERMS = [
    ('start', 365, 120),
    ('pro', 7, 15),
    ('pro', 365, 290),
    ('business', 7, 35),
    ('business', 365, 690),
]


def upgrade() -> None:
    """Upgrade schema: a plan is sold for several terms, all features in all plans (ADR-058)."""
    op.create_table(
        'plan_terms',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('plan_id', sa.Integer(), sa.ForeignKey('plans.id', ondelete='CASCADE'), nullable=False),
        sa.Column('days', sa.Integer(), nullable=False),
        sa.Column('price_usdt', sa.Numeric(10, 2), nullable=False),
        sa.Column('price_uah', sa.Numeric(10, 2), nullable=True),
        sa.Column('price_rub', sa.Numeric(10, 2), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.UniqueConstraint('plan_id', 'days', name='uq_plan_terms_plan_days'),
    )
    op.create_index('ix_plan_terms_plan_id', 'plan_terms', ['plan_id'])
    op.add_column('payments', sa.Column('days', sa.Integer(), nullable=True))
    op.add_column('subscriptions', sa.Column('day_value_usdt', sa.Numeric(10, 4), nullable=True))
    for code, days, price in TERMS:
        op.execute(
            sa.text(
                "INSERT INTO plan_terms (plan_id, days, price_usdt) SELECT id, :days, :price FROM plans WHERE code = :code"
            ).bindparams(code=code, days=days, price=price)
        )
    op.execute("UPDATE plans SET analytics = 'full_export', catalog = true")


def downgrade() -> None:
    """Downgrade schema (the plans keep all features: their old values are not known here)."""
    op.drop_column('subscriptions', 'day_value_usdt')
    op.drop_column('payments', 'days')
    op.drop_index('ix_plan_terms_plan_id', table_name='plan_terms')
    op.drop_table('plan_terms')
