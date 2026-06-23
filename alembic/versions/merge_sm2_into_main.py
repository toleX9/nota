"""merge SM-2 columns into main migration chain

Revision ID: merge_sm2_into_main
Revises: a92afbbdd695
Create Date: 2026-05-15 12:00:00.000000
"""
from alembic import op

revision = "merge_sm2_into_main"
down_revision = "a92afbbdd695"
branch_labels = None
depends_on    = None


def upgrade() -> None:
    # SM-2 columns already exist in the DB (added via fix_sm2_migration.py).
    # This migration exists only to register them in the Alembic chain.
    pass


def downgrade() -> None:
    pass
