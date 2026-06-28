#!/bin/sh
set -e

echo "[start.sh] Running Alembic migrations..."
python -m alembic upgrade head

echo "[start.sh] Starting uvicorn..."
python -m uvicorn app.main:app \
  --host 0.0.0.0 \
  --port "${PORT:-8000}"
