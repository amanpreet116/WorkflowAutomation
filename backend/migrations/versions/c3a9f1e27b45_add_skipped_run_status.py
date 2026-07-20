"""add skipped run_status enum value

Revision ID: c3a9f1e27b45
Revises: bea14aecbd96
Create Date: 2026-07-19 12:45:00.000000

"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'c3a9f1e27b45'
down_revision: Union[str, Sequence[str], None] = 'bea14aecbd96'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add the 'skipped' value to the run_status enum.

    Postgres 12+ allows ALTER TYPE ... ADD VALUE inside a transaction as long as
    the new value isn't used in the same transaction (it isn't here).
    """
    op.execute("ALTER TYPE run_status ADD VALUE IF NOT EXISTS 'skipped'")


def downgrade() -> None:
    """Removing a value from a Postgres enum is not supported without recreating
    the type, so this is intentionally a no-op."""
    pass
