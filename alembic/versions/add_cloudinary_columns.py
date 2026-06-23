"""add_cloudinary_columns

Add Cloudinary media pipeline columns to documents and users tables.

- documents: cloudinary_public_id, cloudinary_url (alongside existing file_url)
- users: avatar_public_id, avatar_url

Revision ID: add_cloudinary_columns
Revises: merge_sm2_into_main
Create Date: 2026-06-11
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "add_cloudinary_columns"
down_revision = "merge_heads_001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("documents") as batch_op:
        batch_op.add_column(
            sa.Column("cloudinary_public_id", sa.String(512), nullable=True)
        )
        batch_op.add_column(
            sa.Column("cloudinary_url", sa.String(2048), nullable=True)
        )

    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(
            sa.Column("avatar_public_id", sa.String(512), nullable=True)
        )
        batch_op.add_column(
            sa.Column("avatar_url", sa.String(2048), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_column("cloudinary_url")
        batch_op.drop_column("cloudinary_public_id")

    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("avatar_url")
        batch_op.drop_column("avatar_public_id")
