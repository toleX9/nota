"""add_study_content_tables

Creates: summaries, quizzes, quiz_questions, quiz_attempts, study_guides
All tables have document_id FKs with CASCADE DELETE.

Revision ID: add_study_content_tables
Revises: add_flashcard_sets
Create Date: 2026-06-11
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision      = "add_study_content_tables"
down_revision = "add_flashcard_sets"
branch_labels = None
depends_on    = None


def upgrade() -> None:
    op.create_table(
        "summaries",
        sa.Column("id",          sa.String(36), primary_key=True),
        sa.Column("document_id", sa.String(36),
                  sa.ForeignKey("documents.id", ondelete="CASCADE"),
                  nullable=False, unique=True, index=True),
        sa.Column("user_id",     sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("overview",              sa.Text,    nullable=False, server_default=""),
        sa.Column("key_concepts_json",     sa.Text,    nullable=False, server_default="[]"),
        sa.Column("important_facts_json",  sa.Text,    nullable=True),
        sa.Column("exam_tips_json",        sa.Text,    nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "quizzes",
        sa.Column("id",             sa.String(36), primary_key=True),
        sa.Column("document_id",    sa.String(36),
                  sa.ForeignKey("documents.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("user_id",        sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("title",          sa.String(255), nullable=False, server_default="Quiz"),
        sa.Column("question_count", sa.Integer,     nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "quiz_questions",
        sa.Column("id",            sa.String(36), primary_key=True),
        sa.Column("quiz_id",       sa.String(36),
                  sa.ForeignKey("quizzes.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("question",      sa.Text,    nullable=False),
        sa.Column("options_json",  sa.Text,    nullable=False, server_default="[]"),
        sa.Column("correct_index", sa.Integer, nullable=False, server_default="0"),
        sa.Column("explanation",   sa.Text,    nullable=True),
    )

    op.create_table(
        "quiz_attempts",
        sa.Column("id",          sa.String(36), primary_key=True),
        sa.Column("quiz_id",     sa.String(36),
                  sa.ForeignKey("quizzes.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("document_id", sa.String(36), nullable=False),
        sa.Column("user_id",     sa.String(36), nullable=False),
        sa.Column("score",  sa.Integer, nullable=False, server_default="0"),
        sa.Column("total",  sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    op.create_table(
        "study_guides",
        sa.Column("id",          sa.String(36), primary_key=True),
        sa.Column("document_id", sa.String(36),
                  sa.ForeignKey("documents.id", ondelete="CASCADE"),
                  nullable=False, unique=True, index=True),
        sa.Column("user_id",     sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("key_concepts_json",    sa.Text, nullable=False, server_default="[]"),
        sa.Column("definitions_json",     sa.Text, nullable=False, server_default="[]"),
        sa.Column("important_facts_json", sa.Text, nullable=True),
        sa.Column("exam_questions_json",  sa.Text, nullable=False, server_default="[]"),
        sa.Column("memory_aids_json",     sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("study_guides")
    op.drop_table("quiz_attempts")
    op.drop_table("quiz_questions")
    op.drop_table("quizzes")
    op.drop_table("summaries")
