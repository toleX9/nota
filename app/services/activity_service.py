"""
app/services/activity_service.py

Streak engine + activity log helper.

Usage (call from any endpoint after a successful action):
    from app.services.activity_service import log_activity
    log_activity(db, user_id, "flashcards_generated",
                 "Generated 10 flashcards from Biology Notes",
                 {"document_title": "Biology Notes", "count": 10})

The function is synchronous and safe to call inside any FastAPI route
(it commits only the new Activity row; it never rolls back the caller's
work because it catches its own exceptions).
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session
from sqlalchemy import select

logger = logging.getLogger(__name__)

# Activity types — kept as constants so callers don't typo them
ACT_DOCUMENT_UPLOADED   = "document_uploaded"
ACT_DOCUMENT_DELETED    = "document_deleted"
ACT_OCR_COMPLETED       = "ocr_completed"
ACT_FLASHCARDS_GENERATED = "flashcards_generated"
ACT_FLASHCARD_REVIEWED  = "flashcard_reviewed"
ACT_QUESTION_ASKED      = "question_asked"
ACT_QUIZ_COMPLETED      = "quiz_completed"
ACT_ACCOUNT_CREATED     = "account_created"

# Emoji prefix per type for readable feed entries
_EMOJI = {
    ACT_DOCUMENT_UPLOADED:    "📄",
    ACT_DOCUMENT_DELETED:     "🗑",
    ACT_OCR_COMPLETED:        "🔍",
    ACT_FLASHCARDS_GENERATED: "✨",
    ACT_FLASHCARD_REVIEWED:   "📖",
    ACT_QUESTION_ASKED:       "💬",
    ACT_QUIZ_COMPLETED:       "🎯",
    ACT_ACCOUNT_CREATED:      "👤",
}


def log_activity(
    db: Session,
    user_id: str,
    activity_type: str,
    description: str,
    metadata: dict[str, Any] | None = None,
) -> None:
    """
    Insert an Activity row and update the UserStreak for this user.
    Silently logs any errors so a streak failure never breaks the main flow.
    """
    from app.models.activity import Activity, UserStreak

    try:
        emoji   = _EMOJI.get(activity_type, "")
        display = f"{emoji} {description}".strip()

        activity = Activity(
            user_id=user_id,
            activity_type=activity_type,
            description=display,
            metadata_json=json.dumps(metadata) if metadata else None,
        )
        db.add(activity)
        db.flush()  # get the id without a separate commit

        _update_streak(db, user_id)
        db.commit()
        logger.info("[activity] %s → %s", activity_type, display)

    except Exception as exc:
        logger.warning("[activity] log_activity failed (non-fatal): %s", exc)
        try:
            db.rollback()
        except Exception:
            pass


def _update_streak(db: Session, user_id: str) -> None:
    """
    Recalculate the UserStreak row for user_id.
    Called inside log_activity, after the Activity row is flushed.
    """
    from app.models.activity import UserStreak

    today = date.today().isoformat()  # "YYYY-MM-DD"

    streak = db.execute(
        select(UserStreak).where(UserStreak.user_id == user_id)
    ).scalar_one_or_none()

    if streak is None:
        streak = UserStreak(
            user_id=user_id,
            current_streak=1,
            longest_streak=1,
            last_activity_date=today,
            total_study_days=1,
            total_sessions=1,
        )
        db.add(streak)
        return

    streak.total_sessions += 1

    if streak.last_activity_date == today:
        # Already logged activity today — no streak change needed
        return

    yesterday = (date.today() - timedelta(days=1)).isoformat()

    if streak.last_activity_date == yesterday:
        # Consecutive day — extend streak
        streak.current_streak += 1
    else:
        # Gap — reset streak to 1
        streak.current_streak = 1

    streak.total_study_days  += 1
    streak.last_activity_date = today
    streak.longest_streak     = max(streak.longest_streak, streak.current_streak)


def get_streak(db: Session, user_id: str) -> dict:
    """Return streak data for a user. Returns zeros if no record exists."""
    from app.models.activity import UserStreak

    streak = db.execute(
        select(UserStreak).where(UserStreak.user_id == user_id)
    ).scalar_one_or_none()

    if not streak:
        return {
            "current_streak": 0,
            "longest_streak": 0,
            "total_study_days": 0,
            "total_sessions": 0,
            "last_activity_date": None,
        }

    return {
        "current_streak":    streak.current_streak,
        "longest_streak":    streak.longest_streak,
        "total_study_days":  streak.total_study_days,
        "total_sessions":    streak.total_sessions,
        "last_activity_date": streak.last_activity_date,
    }


def get_recent_activities(db: Session, user_id: str, limit: int = 20) -> list[dict]:
    """Return the most recent activity entries for a user."""
    from app.models.activity import Activity

    rows = db.execute(
        select(Activity)
        .where(Activity.user_id == user_id)
        .order_by(Activity.created_at.desc())
        .limit(limit)
    ).scalars().all()

    return [
        {
            "id":            r.id,
            "activity_type": r.activity_type,
            "description":   r.description,
            "metadata":      json.loads(r.metadata_json) if r.metadata_json else {},
            "created_at":    r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


def count_month_activity_days(db: Session, user_id: str) -> int:
    """Count distinct study days this calendar month."""
    from app.models.activity import Activity
    from sqlalchemy import func

    now   = datetime.now(timezone.utc)
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    rows = db.execute(
        select(Activity.created_at)
        .where(Activity.user_id == user_id, Activity.created_at >= start)
    ).scalars().all()

    days: set[str] = set()
    for ts in rows:
        if ts:
            days.add(ts.strftime("%Y-%m-%d"))
    return len(days)
