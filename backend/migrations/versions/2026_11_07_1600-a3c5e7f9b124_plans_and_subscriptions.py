"""plans and subscriptions

Revision ID: a3c5e7f9b124
Revises: f1a9d3c6b072
Create Date: 2026-11-07 16:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a3c5e7f9b124'
down_revision: Union[str, Sequence[str], None] = 'f1a9d3c6b072'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# code, name, price, accounts, chats per account, publications per day, AI generations, active campaigns, analytics, order
PLANS = [
    ('start', 'Start', '15.00', 3, 50, 300, 100, 3, 'basic', 1),
    ('pro', 'Pro', '39.00', 15, 200, 2000, 1000, 20, 'full', 2),
    ('business', 'Business', '99.00', 50, 500, 10000, 5000, None, 'full_export', 3),
]


def upgrade() -> None:
    """Upgrade schema: tariffs and subscriptions (ADR-012, ADR-026)."""
    plans = op.create_table(
        'plans',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('code', sa.String(32), nullable=False, unique=True),
        sa.Column('name', sa.String(64), nullable=False),
        sa.Column('price_usdt', sa.Numeric(10, 2), nullable=False),
        sa.Column('period_days', sa.Integer(), nullable=False, server_default='30'),
        sa.Column('max_accounts', sa.Integer()),
        sa.Column('max_chats_per_account', sa.Integer()),
        sa.Column('max_publications_per_day', sa.Integer()),
        sa.Column('max_ai_generations', sa.Integer()),
        sa.Column('max_active_campaigns', sa.Integer()),
        sa.Column('analytics', sa.String(16), nullable=False, server_default='basic'),
        sa.Column('sort_order', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.bulk_insert(
        plans,
        [
            dict(code=c, name=n, price_usdt=p, period_days=30, max_accounts=a, max_chats_per_account=g,
                 max_publications_per_day=d, max_ai_generations=ai, max_active_campaigns=camp, analytics=an, sort_order=o)
            for c, n, p, a, g, d, ai, camp, an, o in PLANS
        ],
    )
    op.create_table(
        'subscriptions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, unique=True),
        sa.Column('plan_id', sa.Integer(), sa.ForeignKey('plans.id'), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('active_until', sa.DateTime(timezone=True), nullable=False),
        sa.Column('is_trial', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_subscriptions_active_until', 'subscriptions', ['active_until'])
    # Users that already exist get the same trial as new ones (3 days of Start from now).
    op.execute(
        "INSERT INTO subscriptions (user_id, plan_id, started_at, active_until, is_trial) "
        "SELECT u.id, (SELECT id FROM plans WHERE code = 'start'), now(), now() + interval '3 days', true FROM users u"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('subscriptions')
    op.drop_table('plans')
