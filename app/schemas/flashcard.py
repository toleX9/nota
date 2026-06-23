from __future__ import annotations

from datetime import datetime
from typing import Optional
from pydantic import BaseModel, ConfigDict


# ── Flashcard Set ─────────────────────────────────────────────────────────────

class FlashcardSetOut(BaseModel):
    id:             str
    document_id:    str
    user_id:        str
    title:          str
    card_count:     int
    document_title: Optional[str] = None   # joined from documents.title
    created_at:     datetime
    updated_at:     datetime

    model_config = ConfigDict(from_attributes=True)


# ── Flashcard ─────────────────────────────────────────────────────────────────

class FlashcardOut(BaseModel):
    id:          str
    user_id:     str
    document_id: Optional[str] = None
    set_id:      Optional[str] = None
    question:    str
    answer:      str
    difficulty:  Optional[str] = None
    status:      str
    ease_factor:   float    = 2.5
    interval:      int      = 0
    repetitions:   int      = 0
    due_date:      Optional[datetime] = None
    last_reviewed: Optional[datetime] = None
    created_at:    datetime
    updated_at:    datetime

    model_config = ConfigDict(from_attributes=True)


# ── Request bodies ────────────────────────────────────────────────────────────

class FlashcardGenerateRequest(BaseModel):
    count: Optional[int] = 10


class FlashcardUpdateRequest(BaseModel):
    status:     Optional[str] = None
    difficulty: Optional[str] = None


class FlashcardReviewRequest(BaseModel):
    """0=Again  1=Hard  2=Good  3=Easy"""
    rating: int


class FlashcardStats(BaseModel):
    total:       int
    due_today:   int
    mastered:    int
    learning:    int
    new:         int
    streak_days: int
