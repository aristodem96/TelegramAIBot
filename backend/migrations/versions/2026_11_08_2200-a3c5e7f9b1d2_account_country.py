"""account country

Revision ID: a3c5e7f9b1d2
Revises: f1b3d5a7c9e1
Create Date: 2026-11-08 22:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a3c5e7f9b1d2'
down_revision: Union[str, Sequence[str], None] = 'f1b3d5a7c9e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: country of the phone number and where the session logs in from (ADR-033). The phone country of
    connected accounts is filled in right away; the login country comes with the next check or chat sync."""
    op.add_column('tg_accounts', sa.Column('phone_country', sa.String(2)))
    op.add_column('tg_accounts', sa.Column('login_country', sa.String(64)))
    op.add_column('tg_accounts', sa.Column('login_country_code', sa.String(2)))
    op.add_column('tg_accounts', sa.Column('login_checked_at', sa.DateTime(timezone=True)))
    op.create_index('ix_tg_accounts_phone_country', 'tg_accounts', ['phone_country'])

    from app.services.telegram.country import phone_country

    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, phone FROM tg_accounts WHERE phone IS NOT NULL")).fetchall()
    for account_id, phone in rows:
        code = phone_country(phone)
        if code:
            conn.execute(sa.text("UPDATE tg_accounts SET phone_country = :c WHERE id = :i"), {"c": code, "i": account_id})


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_tg_accounts_phone_country', table_name='tg_accounts')
    op.drop_column('tg_accounts', 'login_checked_at')
    op.drop_column('tg_accounts', 'login_country_code')
    op.drop_column('tg_accounts', 'login_country')
    op.drop_column('tg_accounts', 'phone_country')
