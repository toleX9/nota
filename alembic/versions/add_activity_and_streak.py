"""add activity and streak tables

Revision ID: add_activity_and_streak
Revises: merge_sm2_into_main
Create Date: 2026-06-02 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision      = "add_activity_and_streak"
down_revision = "merge_sm2_into_main"
branch_labels = None
depends_on    = None


def upgrade() -> None:
    # ── activities ─────────────────────────────────────────────────────────
    op.create_table(
        "activities",
        sa.Column("id",            sa.String(36),  primary_key=True),
        sa.Column("user_id",       sa.String(36),  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("activity_type", sa.String(50),  nullable=False),
        sa.Column("description",   sa.String(500), nullable=False, server_default=""),
        sa.Column("metadata_json", sa.Text,        nullable=True),
        sa.Column("created_at",    sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_activities_user_id_created", "activities", ["user_id", "created_at"])

    # ── user_streaks ────────────────────────────────────────────────────────
    op.create_table(
        "user_streaks",
        sa.Column("user_id",            sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("current_streak",     sa.Integer,    nullable=False, server_default="0"),
        sa.Column("longest_streak",     sa.Integer,    nullable=False, server_default="0"),
        sa.Column("last_activity_date", sa.String(10), nullable=True),
        sa.Column("total_study_days",   sa.Integer,    nullable=False, server_default="0"),
        sa.Column("total_sessions",     sa.Integer,    nullable=False, server_default="0"),
        sa.Column("updated_at",         sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("user_streaks")
    op.drop_index("ix_activities_user_id_created", table_name="activities")
    op.drop_table("activities")
