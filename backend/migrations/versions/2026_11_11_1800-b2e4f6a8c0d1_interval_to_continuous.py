"""interval campaigns become continuous; continuous ones get sender mode "all" (ADR-040)

Campaigns created as "continuous" so far meant "every account writes to all its groups": that is now the sender mode
"all". Interval campaigns are the same as continuous ones with one account per group since live sending, so they
keep their sender mode and interval (the gap per group).

Revision ID: b2e4f6a8c0d1
Revises: a1d3e5f7b9c2
Create Date: 2026-11-11 18:00:00
"""

from typing import Sequence, Union

from alembic import op

revision: str = "b2e4f6a8c0d1"
down_revision: Union[str, Sequence[str], None] = "a1d3e5f7b9c2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE campaigns SET sender_mode = 'all' WHERE schedule_type = 'continuous'")
    op.execute("UPDATE campaigns SET schedule_type = 'continuous' WHERE schedule_type = 'interval'")


def downgrade() -> None:
    op.execute("UPDATE campaigns SET schedule_type = 'interval' WHERE schedule_type = 'continuous' AND sender_mode <> 'all'")
    op.execute("UPDATE campaigns SET sender_mode = 'any' WHERE sender_mode = 'all'")
