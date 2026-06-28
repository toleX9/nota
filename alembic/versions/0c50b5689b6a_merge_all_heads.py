"""merge_all_heads

Revision ID: 0c50b5689b6a
Revises: add_payments_table, add_study_mode_questions
Create Date: 2026-06-27 18:37:17.541999

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0c50b5689b6a'
down_revision: Union[str, Sequence[str], None] = ('add_payments_table', 'add_study_mode_questions')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
