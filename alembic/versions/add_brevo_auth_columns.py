"""add_brevo_auth_columns

Revision ID: add_brevo_auth_columns
Revises: 0c50b5689b6a
Create Date: 2026-07-13

Adds password reset and email verification columns to the users table.
Required by the Brevo email integration added in this release.

All ADD COLUMN statements use IF NOT EXISTS so this migration is safe
to run against a database where the columns were added manually.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

# revision identifiers
revision       = "add_brevo_auth_columns"
down_revision  = "0c50b5689b6a"
branch_labels  = None
depends_on     = None


def upgrade() -> None:
    # PostgreSQL supports ADD COLUMN IF NOT EXISTS natively.
    # All four columns added in a single ALTER TABLE statement.
    op.execute("""
        ALTER TABLE users
        ADD COLUMN IF NOT EXISTS reset_token_hash        VARCHAR(64),
        ADD COLUMN IF NOT EXISTS reset_token_expiry      TIMESTAMP WITH TIME ZONE,
        ADD COLUMN IF NOT EXISTS email_verified          BOOLEAN NOT NULL DEFAULT FALSE,
        ADD COLUMN IF NOT EXISTS verification_token_hash VARCHAR(64)
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE users
        DROP COLUMN IF EXISTS reset_token_hash,
        DROP COLUMN IF EXISTS reset_token_expiry,
        DROP COLUMN IF EXISTS email_verified,
        DROP COLUMN IF EXISTS verification_token_hash
    """)
