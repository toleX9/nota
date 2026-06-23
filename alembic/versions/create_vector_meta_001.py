"""create vector_meta table

Revision ID: create_vector_meta_001
Revises: c44b6bf4f800
Create Date: 2025-01-01 00:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = "create_vector_meta_001"
down_revision = "c44b6bf4f800"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "vector_meta",
        sa.Column("id",          sa.String(36),  primary_key=True),
        sa.Column("document_id", sa.String(36),  sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, unique=True, index=True),
        sa.Column("chunk_count", sa.Integer(),   nullable=False, server_default="0"),
        sa.Column("embedded_at", sa.DateTime(),  server_default=sa.text("CURRENT_TIMESTAMP")),
    )


def downgrade() -> None:
    op.drop_table("vector_meta")
