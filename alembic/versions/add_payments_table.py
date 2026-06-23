"""add_payments_table

Creates the payments table for Paystack billing history.

Revision ID: add_payments_table
Revises: add_billing_columns
Create Date: 2026-06-11
"""
from alembic import op
import sqlalchemy as sa

revision      = "add_payments_table"
down_revision = "add_billing_columns"
branch_labels = None
depends_on    = None


def upgrade() -> None:
    op.create_table(
        "payments",
        sa.Column("id",          sa.String(36), primary_key=True),
        sa.Column("user_id",     sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("reference",   sa.String(255), unique=True, nullable=False, index=True),
        sa.Column("paystack_id", sa.String(255), nullable=True),
        sa.Column("amount",      sa.Integer,     nullable=False),
        sa.Column("currency",    sa.String(10),  nullable=False, server_default="GHS"),
        sa.Column("status",      sa.String(20),  nullable=False, server_default="pending"),
        sa.Column("plan",        sa.String(50),  nullable=False, server_default="pro"),
        sa.Column("channel",     sa.String(50),  nullable=True),
        sa.Column("ip_address",  sa.String(64),  nullable=True),
        sa.Column("paid_at",     sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at",  sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at",  sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("payments")
