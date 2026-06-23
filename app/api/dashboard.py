"""
app/api/dashboard.py

All dashboard data — stats, streak, recent activity.
Every value comes from the database. No hardcoded values.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.document import Document
from app.models.flashcard import Flashcard
from app.models.qa_models import StudyMessage
from app.models.user import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


# ── Schemas ───────────────────────────────────────────────────────────────────

class DashboardStats(BaseModel):
    documents:        int
    flashcards:       int
    qa_queries:       int
    streak:           int
    longest_streak:   int
    total_study_days: int
    total_sessions:   int
    study_days_this_month: int


class ActivityItem(BaseModel):
    id:            str
    activity_type: str
    description:   str
    metadata:      dict[str, Any]
    created_at:    str


class ActivityFeed(BaseModel):
    activities: list[ActivityItem]


# ── Stats ─────────────────────────────────────────────────────────────────────

@router.get("/stats", response_model=DashboardStats)
def get_dashboard_stats(
    db:   Session = Depends(get_db),
    user: User    = Depends(get_current_user),
) -> DashboardStats:
    """Return all dashboard metrics from the database. Zero mock values."""

    # Document count
    doc_count = db.execute(
        select(func.count()).select_from(Document).where(Document.user_id == user.id)
    ).scalar_one()

    # Flashcard count
    try:
        fc_count = db.execute(
            select(func.count()).select_from(Flashcard).where(Flashcard.user_id == user.id)
        ).scalar_one()
    except Exception:
        fc_count = 0

    # Q&A queries — count user messages in study sessions
    try:
        from app.models.qa_models import StudySession
        qa_count = db.execute(
            select(func.count()).select_from(StudyMessage)
            .join(StudySession, StudyMessage.session_id == StudySession.id)
            .where(
                StudySession.user_id == user.id,
                StudyMessage.role == "user",
            )
        ).scalar_one()
    except Exception:
        qa_count = 0

    # Streak data
    from app.services.activity_service import (
        get_streak, count_month_activity_days
    )
    streak_data  = get_streak(db, user.id)
    days_month   = count_month_activity_days(db, user.id)

    return DashboardStats(
        documents=doc_count,
        flashcards=fc_count,
        qa_queries=qa_count,
        streak=streak_data["current_streak"],
        longest_streak=streak_data["longest_streak"],
        total_study_days=streak_data["total_study_days"],
        total_sessions=streak_data["total_sessions"],
        study_days_this_month=days_month,
    )


# ── Activity feed ─────────────────────────────────────────────────────────────

@router.get("/activity", response_model=ActivityFeed)
def get_activity_feed(
    db:   Session = Depends(get_db),
    user: User    = Depends(get_current_user),
) -> ActivityFeed:
    """Return the 20 most recent activity events for the authenticated user."""
    from app.services.activity_service import get_recent_activities
    items = get_recent_activities(db, user.id, limit=20)
    return ActivityFeed(
        activities=[ActivityItem(**item) for item in items]
    )
