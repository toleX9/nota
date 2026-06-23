"""add_flashcard_sets — document-scoped flashcard sets

Creates the flashcard_sets table, adds set_id to flashcards,
and backfills one set per unique document_id already in flashcards.
No existing cards are deleted.

Revision ID: add_flashcard_sets
Revises: add_cloudinary_columns
Create Date: 2026-06-11
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

revision      = "add_flashcard_sets"
down_revision = "add_cloudinary_columns"
branch_labels = None
depends_on    = None


def upgrade() -> None:
    bind = op.get_bind()

    # ── 1. Create flashcard_sets table ────────────────────────────────────────
    op.create_table(
        "flashcard_sets",
        sa.Column("id",          sa.String(36),  primary_key=True),
        sa.Column("document_id", sa.String(36),
                  sa.ForeignKey("documents.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("user_id",     sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("title",      sa.String(255), nullable=False, server_default="Untitled Set"),
        sa.Column("card_count", sa.Integer(),   nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )

    # ── 2. Add set_id column to flashcards (nullable so backfill can follow) ──
    with op.batch_alter_table("flashcards") as batch_op:
        batch_op.add_column(
            sa.Column("set_id", sa.String(36),
                      sa.ForeignKey("flashcard_sets.id", ondelete="CASCADE"),
                      nullable=True, index=True)
        )

    # ── 3. Backfill: one set per (document_id, user_id) pair ─────────────────
    #    Query distinct (document_id, user_id) pairs that have cards.
    #    For each pair: create a flashcard_set, then update all matching cards.
    rows = bind.execute(text(
        "SELECT DISTINCT f.document_id, f.user_id, d.title "
        "FROM flashcards f "
        "LEFT JOIN documents d ON d.id = f.document_id "
        "WHERE f.document_id IS NOT NULL"
    )).fetchall()

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    for row in rows:
        doc_id  = row[0]
        user_id = row[1]
        doc_title = row[2] or "Untitled Set"

        set_id = str(uuid.uuid4())

        # Count cards for this document
        count_result = bind.execute(
            text("SELECT COUNT(*) FROM flashcards WHERE document_id = :did AND user_id = :uid"),
            {"did": doc_id, "uid": user_id}
        ).scalar()
        card_count = count_result or 0

        # Insert set
        bind.execute(
            text(
                "INSERT INTO flashcard_sets (id, document_id, user_id, title, card_count, created_at, updated_at) "
                "VALUES (:id, :did, :uid, :title, :cnt, :now, :now)"
            ),
            {"id": set_id, "did": doc_id, "uid": user_id,
             "title": doc_title, "cnt": card_count, "now": now_iso}
        )

        # Assign all matching cards to this set
        bind.execute(
            text("UPDATE flashcards SET set_id = :sid WHERE document_id = :did AND user_id = :uid"),
            {"sid": set_id, "did": doc_id, "uid": user_id}
        )


def downgrade() -> None:
    with op.batch_alter_table("flashcards") as batch_op:
        batch_op.drop_column("set_id")

    op.drop_table("flashcard_sets")
