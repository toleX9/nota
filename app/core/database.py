from __future__ import annotations

import logging
import os
from typing import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker, Session

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    """SQLAlchemy Declarative Base."""


def _resolve_database_url() -> str:
    """
    Resolve the database URL with production safety checks.

    Rules:
      1. Railway injects DATABASE_URL as postgres:// — SQLAlchemy needs postgresql://
      2. Never use SQLite when running on Railway (RAILWAY_ENVIRONMENT is set)
      3. Fall back to SQLite only in local dev (no Railway env vars present)
    """
    # Read directly from env so Railway's injected value is always used
    url = os.environ.get("DATABASE_URL", "")

    # Railway (and Heroku) inject postgres:// but SQLAlchemy 1.4+ requires postgresql://
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
        logger.info("[database] Rewrote postgres:// -> postgresql://")

    if not url:
        is_railway = bool(
            os.environ.get("RAILWAY_ENVIRONMENT")
            or os.environ.get("RAILWAY_PROJECT_ID")
            or os.environ.get("RAILWAY_SERVICE_ID")
        )
        if is_railway:
            raise RuntimeError(
                "DATABASE_URL is not set on Railway. "
                "Add a PostgreSQL service to your project: "
                "Railway dashboard -> your project -> New Service -> Database -> PostgreSQL. "
                "Railway will inject DATABASE_URL automatically."
            )
        # Local dev — fall back to config (which may point to SQLite or a local PG)
        settings = get_settings()
        url = settings.DATABASE_URL
        logger.info("[database] No DATABASE_URL env var — using config default")

    return url


def _build_connect_args(database_url: str) -> dict:
    # SQLite needs check_same_thread=False for multi-threaded FastAPI
    if database_url.startswith("sqlite"):
        return {"check_same_thread": False}
    return {}


def get_engine():
    db_url = _resolve_database_url()

    engine = create_engine(
        db_url,
        future=True,
        pool_pre_ping=True,   # auto-reconnect when Railway drops idle connections
        connect_args=_build_connect_args(db_url),
    )

    # Enable foreign keys for SQLite only
    if db_url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def set_sqlite_pragma(dbapi_connection, connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    logger.info(
        "[database] engine created: %s",
        engine.url.render_as_string(hide_password=True),
    )
    return engine


# Engine and Session factory — created once at module import
engine = get_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def get_db() -> Generator[Session, None, None]:
    """
    FastAPI dependency — provides a DB session per request.
    Rolls back on unhandled exception, always closes on exit.
    Each endpoint is responsible for its own db.commit().
    """
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
