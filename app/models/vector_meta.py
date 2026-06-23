"""
app/models/vector_meta.py

Tracks which documents have been embedded into ChromaDB.
NOTE: No backref on Document — avoids lazy-load queries on delete.
"""
from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _uuid() -> str:
    return str(uuid4())


class VectorMeta(Base):
    __tablename__ = "vector_meta"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    document_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("documents.id", ondelete="CASCADE"),
        unique=True,
        index=True,
        nullable=False,
    )
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    embedded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # ── NO relationship/backref here ──────────────────────────────────────────
    # Adding a backref to Document causes SQLAlchemy to query this table
    # on every Document load/delete, which crashes if the table doesn't exist.
