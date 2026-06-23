"""add_user_plan — add plan column to users table

Revision ID: add_user_plan
Revises: add_study_content_tables
Create Date: 2026-06-11
"""
from alembic import op
import sqlalchemy as sa

revision      = "add_user_plan"
down_revision = "add_study_content_tables"
branch_labels = None
depends_on    = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(
            sa.Column("plan", sa.String(20), nullable=False, server_default="free")
        )


def downgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("plan")
