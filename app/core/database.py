from __future__ import annotations

from typing import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker, Session

from app.core.config import get_settings


class Base(DeclarativeBase):
    """SQLAlchemy Declarative Base."""


def _build_connect_args(database_url: str) -> dict:
    # Needed for SQLite to allow usage in multi-threaded FastAPI
    if database_url.startswith("sqlite"):
        return {"check_same_thread": False}
    return {}


from sqlalchemy import event

def get_engine():
    settings = get_settings()
    engine = create_engine(
        settings.DATABASE_URL,
        future=True,
        pool_pre_ping=True,
        connect_args=_build_connect_args(settings.DATABASE_URL),
    )
    
    # Enable foreign keys for SQLite
    if settings.DATABASE_URL.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def set_sqlite_pragma(dbapi_connection, connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
            
    return engine


# Engine and Session factory (created once at import)
engine = get_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def get_db() -> Generator[Session, None, None]:
    """
    FastAPI dependency that provides a database session.

    ✅ FIX: Removed the db.commit() that was here before.
    Committing inside get_db() caused a double-commit conflict when the
    endpoint already called db.commit() itself, and silently ate errors.
    Each endpoint is responsible for its own commit.
    get_db() only handles rollback on error and guaranteed session close.
    """
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()