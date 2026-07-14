#!/bin/bash
set -e

echo "[start.sh] Starting Nota backend..."
echo "[start.sh] Creating/verifying database tables..."

python -c "
import sys
import logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('startup')

try:
    from app.core.database import engine, Base

    # Import every model so Base.metadata knows about all tables
    from app.models import user as _u
    from app.models import document as _d
    from app.models import flashcard as _f
    from app.models import study_content as _sc
    from app.models import payment as _p
    from app.models import qa_models as _qa
    from app.models import vector_meta as _vm
    from app.models import activity as _act

    # create_all is safe to run on every deploy:
    # - creates tables that don't exist
    # - leaves existing tables and data completely untouched
    Base.metadata.create_all(bind=engine)

    # ── Safe column additions for existing deployments ─────────────────────
    # PostgreSQL ALTER TABLE ... ADD COLUMN IF NOT EXISTS is idempotent.
    # These handle the case where the users table already exists but is
    # missing the new email/reset columns added in this release.
    from sqlalchemy import text, inspect as _inspect
    dialect = engine.dialect.name
    existing_cols = {c['name'] for c in _inspect(engine).get_columns('users')}

    new_columns = [
        ('reset_token_hash',          'VARCHAR(64)'),
        ('reset_token_expiry',        'TIMESTAMP WITH TIME ZONE'),
        ('email_verified',            'BOOLEAN NOT NULL DEFAULT FALSE'),
        ('verification_token_hash',   'VARCHAR(64)'),
    ]

    with engine.begin() as conn:
        for col_name, col_def in new_columns:
            if col_name not in existing_cols:
                if dialect == 'postgresql':
                    sql = f'ALTER TABLE users ADD COLUMN IF NOT EXISTS {col_name} {col_def}'
                else:
                    # SQLite does not support IF NOT EXISTS on ALTER TABLE
                    sql = f'ALTER TABLE users ADD COLUMN {col_name} {col_def}'
                try:
                    conn.execute(text(sql))
                    logger.info(f'Added column users.{col_name}')
                except Exception as col_err:
                    # Column may already exist (SQLite race) — non-fatal
                    logger.warning(f'Column {col_name} skipped: {col_err}')

    from sqlalchemy import inspect
    tables = inspect(engine).get_table_names()
    logger.info(f'Database ready. Tables: {len(tables)}')
    for t in sorted(tables):
        logger.info(f'  {t}')

except Exception as e:
    logger.error(f'Database setup failed: {e}')
    sys.exit(1)
"

echo "[start.sh] Running Alembic migrations..."
python -m alembic upgrade head 2>/dev/null || echo "[start.sh] Alembic upgrade skipped (already current or non-fatal error)"

echo "[start.sh] Starting uvicorn..."
exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}