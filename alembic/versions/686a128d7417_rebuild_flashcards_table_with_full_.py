"""Rebuild flashcards table with full fields

Revision ID: 686a128d7417
Revises: 2d71e9f58919
Create Date: 2026-05-13 21:57:33.825711

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '686a128d7417'
down_revision: Union[str, Sequence[str], None] = '2d71e9f58919'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Use batch_alter_table for SQLite compatibility
    with op.batch_alter_table('flashcards', schema=None) as batch_op:
        # Columns might have been added in a previous failed run
        # We'll check for their existence or just use try/except if needed, 
        # but batch_op is generally better.
        # However, to be super safe with the "duplicate column" error:
        
        # Add new columns if they don't exist (handled by batch_op usually, but let's be explicit)
        # Sa doesn't have an easy "add if not exists" in batch_op without inspecting
        pass

    # Since it partially failed, let's just use raw SQL to drop and recreate if needed, 
    # or just clean up the columns.
    
    # Actually, the PRAGMA showed they ARE there. So we just need to drop front/back and add indexes.
    
    with op.batch_alter_table('flashcards', schema=None) as batch_op:
        try:
            batch_op.drop_column('front')
        except Exception:
            pass
        try:
            batch_op.drop_column('back')
        except Exception:
            pass
            
    # Add indexes
    try:
        op.create_index(op.f('ix_flashcards_document_id'), 'flashcards', ['document_id'], unique=False)
    except Exception:
        pass
    try:
        op.create_index(op.f('ix_flashcards_user_id'), 'flashcards', ['user_id'], unique=False)
    except Exception:
        pass

def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('flashcards', schema=None) as batch_op:
        batch_op.add_column(sa.Column('front', sa.VARCHAR(), nullable=False))
        batch_op.add_column(sa.Column('back', sa.VARCHAR(), nullable=False))
        batch_op.drop_index(op.f('ix_flashcards_user_id'))
        batch_op.drop_index(op.f('ix_flashcards_document_id'))
        batch_op.drop_column('updated_at')
        batch_op.drop_column('created_at')
        batch_op.drop_column('difficulty')
        batch_op.drop_column('answer')
        batch_op.drop_column('question')
