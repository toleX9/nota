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

    from sqlalchemy import inspect
    tables = inspect(engine).get_table_names()
    logger.info(f'Database ready. Tables: {len(tables)}')
    for t in sorted(tables):
        logger.info(f'  {t}')

except Exception as e:
    logger.error(f'Database setup failed: {e}')
    sys.exit(1)
"

echo "[start.sh] Starting uvicorn..."
exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}
