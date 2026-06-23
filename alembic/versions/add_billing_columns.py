"""add_billing_columns

Adds Paystack billing fields to the users table.

Revision ID: add_billing_columns
Revises: add_user_plan
Create Date: 2026-06-11
"""
from alembic import op
import sqlalchemy as sa

revision      = "add_billing_columns"
down_revision = "add_user_plan"
branch_labels = None
depends_on    = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("subscription_status",        sa.String(50),   nullable=True))
        batch_op.add_column(sa.Column("paystack_customer_code",     sa.String(255),  nullable=True))
        batch_op.add_column(sa.Column("paystack_subscription_code", sa.String(255),  nullable=True))
        batch_op.add_column(sa.Column("last_payment_date",   sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("current_period_end",  sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("current_period_end")
        batch_op.drop_column("last_payment_date")
        batch_op.drop_column("paystack_subscription_code")
        batch_op.drop_column("paystack_customer_code")
        batch_op.drop_column("subscription_status")
