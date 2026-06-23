"""merge all heads into single chain

Revision ID: merge_heads_001
Revises: add_activity_and_streak, create_vector_meta_001
Create Date: 2026-06-02 00:01:00.000000
"""
from alembic import op

revision      = "merge_heads_001"
down_revision = ("add_activity_and_streak", "create_vector_meta_001")
branch_labels = None
depends_on    = None


def upgrade() -> None:
    pass  # merge only — no schema changes


def downgrade() -> None:
    pass
