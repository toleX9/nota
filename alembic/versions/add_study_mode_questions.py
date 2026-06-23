"""add_study_mode_questions

Creates study_mode_questions table — separate from quiz_questions.
Study Mode is self-assessed, not scored. Questions stored independently.

Revision ID: add_study_mode_questions
Revises: add_study_content_tables
Create Date: 2026-06-12
"""
from alembic import op
import sqlalchemy as sa

revision      = "add_study_mode_questions"
down_revision = "add_study_content_tables"
branch_labels = None
depends_on    = None


def upgrade() -> None:
    op.create_table(
        "study_mode_questions",
        sa.Column("id",          sa.String(36), primary_key=True),
        sa.Column("document_id", sa.String(36),
                  sa.ForeignKey("documents.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("user_id",     sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("question",    sa.Text,    nullable=False),
        sa.Column("answer",      sa.Text,    nullable=False),
        sa.Column("difficulty",  sa.String(20), nullable=True),
        sa.Column("created_at",  sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("study_mode_questions")
