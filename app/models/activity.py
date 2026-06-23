"""
app/models/activity.py

Activity log for recent activity feed + study streak computation.

activity_type values:
  document_uploaded   — user uploaded a document
  document_deleted    — user deleted a document
  ocr_completed       — OCR extraction finished on a document
  flashcards_generated — AI generated flashcards for a document
  flashcard_reviewed  — user completed a flashcard review session
  question_asked      — user asked a Q&A question
  quiz_completed      — user finished a quiz (future)
  account_created     — new user signup

metadata JSON examples:
  {"document_title": "Biology Notes", "filename": "bio.pdf", "count": 25}
  {"document_title": "Biology Notes", "question": "What is mitosis?"}
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def _uuid() -> str:
    return str(uuid4())


class Activity(Base):
    __tablename__ = "activities"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    activity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    # Human-readable summary, e.g. "Uploaded Biology Notes.pdf"
    description: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    # Optional JSON metadata (document title, counts, etc.)
    metadata_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    user = relationship("User", backref="activities", passive_deletes=True)

    __table_args__ = (
        Index("ix_activities_user_id_created", "user_id", "created_at"),
    )


class UserStreak(Base):
    """
    One row per user.  Updated by the streak engine every time a study
    action is recorded.
    """
    __tablename__ = "user_streaks"

    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )

    current_streak: Mapped[int] = mapped_column(default=0)
    longest_streak: Mapped[int] = mapped_column(default=0)
    # ISO date string "YYYY-MM-DD" of the last day a study action was taken
    last_activity_date: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    # Total distinct days the user studied
    total_study_days: Mapped[int] = mapped_column(default=0)
    # Total number of activity events
    total_sessions: Mapped[int] = mapped_column(default=0)

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    user = relationship("User", backref="streak", passive_deletes=True, uselist=False)
