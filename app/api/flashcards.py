"""
app/api/flashcards.py

Document-scoped flashcard sets + CRUD.

Every flashcard query is scoped through set_id — no unscoped global queries.

Routes
------
GET  /flashcard-sets                      — list all sets for user
GET  /flashcard-sets/:set_id              — set metadata
GET  /flashcard-sets/:set_id/cards        — cards in a set
DELETE /flashcard-sets/:set_id            — delete set + cascade

POST /flashcards/generate/:document_id    — generate cards, create/reuse set
PUT  /flashcards/:id                      — update card
DELETE /flashcards/:id                    — delete single card
POST /flashcards/:id/review               — SM-2 review
GET  /flashcards/due                      — due cards (scoped by user)
GET  /flashcards/stats                    — stats (scoped by user)
GET  /flashcards/count                    — total count for user
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.document import Document
from app.models.flashcard import Flashcard, FlashcardSet
from app.models.user import User
from app.schemas.flashcard import (
    FlashcardGenerateRequest,
    FlashcardOut,
    FlashcardReviewRequest,
    FlashcardSetOut,
    FlashcardStats,
    FlashcardUpdateRequest,
)
from app.services.sm2 import review as sm2_review

logger = logging.getLogger(__name__)

# Two routers — one for sets, one for cards (merged into app at different prefixes)
sets_router  = APIRouter(prefix="/flashcard-sets",  tags=["Flashcard Sets"])
cards_router = APIRouter(prefix="/flashcards",       tags=["Flashcards"])


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _resolve_file_path(file_url: str) -> str:
    upload_dir = os.path.join(os.getcwd(), os.getenv("UPLOAD_DIR", "uploads"))
    if "/uploads/" in file_url:
        rel = file_url.split("/uploads/", 1)[1]
        return os.path.join(upload_dir, rel)
    return file_url


def _set_out(s: FlashcardSet) -> FlashcardSetOut:
    """Build FlashcardSetOut, joining document title."""
    return FlashcardSetOut(
        id=s.id,
        document_id=s.document_id,
        user_id=s.user_id,
        title=s.title,
        card_count=s.card_count,
        document_title=s.document.title if s.document else None,
        created_at=s.created_at,
        updated_at=s.updated_at,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Flashcard Sets Routes
# ─────────────────────────────────────────────────────────────────────────────

@sets_router.get("", response_model=list[FlashcardSetOut])
def list_sets(
    db:   Session = Depends(get_db),
    user: User    = Depends(get_current_user),
):
    """Return all flashcard sets for the authenticated user, newest first."""
    sets = (
        db.execute(
            select(FlashcardSet)
            .where(FlashcardSet.user_id == user.id)
            .order_by(FlashcardSet.created_at.desc())
        )
        .scalars().all()
    )
    return [_set_out(s) for s in sets]


@sets_router.get("/{set_id}", response_model=FlashcardSetOut)
def get_set(
    set_id: str,
    db:     Session = Depends(get_db),
    user:   User    = Depends(get_current_user),
):
    """Return metadata for a single set."""
    s = db.execute(select(FlashcardSet).where(FlashcardSet.id == set_id)).scalar_one_or_none()
    if not s:
        raise HTTPException(status_code=404, detail="Flashcard set not found")
    if s.user_id != user.id:
        raise HTTPException(status_code=403, detail="Forbidden")
    return _set_out(s)


@sets_router.get("/{set_id}/cards", response_model=list[FlashcardOut])
def get_set_cards(
    set_id: str,
    db:     Session = Depends(get_db),
    user:   User    = Depends(get_current_user),
):
    """Return all cards belonging to a set (scoped — no cross-set leakage)."""
    s = db.execute(select(FlashcardSet).where(FlashcardSet.id == set_id)).scalar_one_or_none()
    if not s:
        raise HTTPException(status_code=404, detail="Flashcard set not found")
    if s.user_id != user.id:
        raise HTTPException(status_code=403, detail="Forbidden")

    cards = (
        db.execute(
            select(Flashcard)
            .where(Flashcard.set_id == set_id)
            .order_by(Flashcard.created_at.asc())
        )
        .scalars().all()
    )
    return [FlashcardOut.model_validate(c) for c in cards]


@sets_router.delete("/{set_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_set(
    set_id: str,
    db:     Session = Depends(get_db),
    user:   User    = Depends(get_current_user),
) -> Response:
    """Delete a set and cascade to all its cards."""
    s = db.execute(select(FlashcardSet).where(FlashcardSet.id == set_id)).scalar_one_or_none()
    if not s:
        raise HTTPException(status_code=404, detail="Flashcard set not found")
    if s.user_id != user.id:
        raise HTTPException(status_code=403, detail="Forbidden")
    db.delete(s)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ─────────────────────────────────────────────────────────────────────────────
# Flashcard CRUD (scoped through set_id)
# ─────────────────────────────────────────────────────────────────────────────

@cards_router.get("/count")
def count_flashcards(
    db:   Session = Depends(get_db),
    user: User    = Depends(get_current_user),
):
    count = db.execute(
        select(func.count(Flashcard.id)).where(Flashcard.user_id == user.id)
    ).scalar() or 0
    return {"count": count}


@cards_router.post(
    "/generate/{document_id}",
    response_model=FlashcardSetOut,
    status_code=status.HTTP_201_CREATED,
)
def generate_flashcards(
    document_id: str,
    body: FlashcardGenerateRequest = FlashcardGenerateRequest(),
    db:   Session = Depends(get_db),
    user: User    = Depends(get_current_user),
):
    """
    Generate AI flashcards for a document.
    Creates a new FlashcardSet, generates cards assigned to that set.
    Returns the created set (with card_count).
    Flashcards are available on the free plan.
    """
    # flashcards are free — no plan gate needed
    # 1. Verify document ownership
    doc = db.execute(select(Document).where(Document.id == document_id)).scalar_one_or_none()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    if doc.user_id != user.id:
        raise HTTPException(status_code=403, detail="Forbidden")

    # 2. Get text
    text = ""
    if getattr(doc, "extracted_text", None) and doc.extracted_text.strip():
        text = doc.extracted_text.strip()
    else:
        file_path = _resolve_file_path(doc.file_url)
        if not os.path.exists(file_path):
            raise HTTPException(
                status_code=422,
                detail=f"Document file not found on disk at: {file_path}. "
                       "Please delete and re-upload this document.",
            )
        from app.services.document_parser import extract_text as _extract
        text = _extract(file_path)

    if not text or not text.strip():
        raise HTTPException(
            status_code=422,
            detail="Could not extract text from this document.",
        )

    # 3. Chunk and generate
    from app.services.document_parser import chunk_text
    chunks = chunk_text(text, max_chars=12_000)
    selected_text = chunks[0]
    count = min(max(body.count or 10, 1), 25)

    try:
        from app.services.ai_service import generate_flashcards as ai_generate
        raw_cards = ai_generate(selected_text, count=count)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        logger.exception("AI generation failed: %s", exc)
        raise HTTPException(status_code=502, detail=f"AI generation failed: {str(exc)[:200]}")

    if not raw_cards:
        raise HTTPException(status_code=502, detail="AI returned no flashcards.")

    # 4. Create the set first
    new_set = FlashcardSet(
        id          = str(uuid4()),
        document_id = doc.id,
        user_id     = user.id,
        title       = doc.title,
        card_count  = len(raw_cards),
    )
    db.add(new_set)
    db.flush()   # get new_set.id before inserting cards

    # 5. Persist cards, all scoped to new_set.id
    for card_data in raw_cards:
        db.add(Flashcard(
            id          = str(uuid4()),
            user_id     = user.id,
            document_id = doc.id,
            set_id      = new_set.id,
            question    = card_data["question"],
            answer      = card_data["answer"],
            difficulty  = card_data.get("difficulty", "medium"),
            status      = "new",
        ))

    db.commit()
    db.refresh(new_set)

    logger.info("generate_flashcards: set %s | %d cards | doc %s", new_set.id, len(raw_cards), document_id)

    # Log activity
    try:
        from app.services.activity_service import log_activity, ACT_FLASHCARDS_GENERATED
        log_activity(
            db, user.id, ACT_FLASHCARDS_GENERATED,
            f"Generated {len(raw_cards)} flashcards from {doc.title}",
            {"document_title": doc.title, "count": len(raw_cards), "set_id": new_set.id},
        )
    except Exception:
        pass

    return _set_out(new_set)


@cards_router.put("/{flashcard_id}", response_model=FlashcardOut)
def update_flashcard(
    flashcard_id: str,
    body: FlashcardUpdateRequest,
    db:   Session = Depends(get_db),
    user: User    = Depends(get_current_user),
):
    card = db.execute(select(Flashcard).where(Flashcard.id == flashcard_id)).scalar_one_or_none()
    if not card:
        raise HTTPException(status_code=404, detail="Flashcard not found")
    if card.user_id != user.id:
        raise HTTPException(status_code=403, detail="Forbidden")
    if body.status is not None:
        card.status = body.status
    if body.difficulty is not None:
        card.difficulty = body.difficulty
    db.commit()
    db.refresh(card)
    return FlashcardOut.model_validate(card)


@cards_router.delete("/{flashcard_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_flashcard(
    flashcard_id: str,
    db:   Session = Depends(get_db),
    user: User    = Depends(get_current_user),
) -> Response:
    card = db.execute(select(Flashcard).where(Flashcard.id == flashcard_id)).scalar_one_or_none()
    if not card:
        raise HTTPException(status_code=404, detail="Flashcard not found")
    if card.user_id != user.id:
        raise HTTPException(status_code=403, detail="Forbidden")

    set_id = card.set_id
    db.delete(card)
    db.flush()

    # Update card_count on the parent set
    if set_id:
        remaining = db.execute(
            select(func.count(Flashcard.id)).where(Flashcard.set_id == set_id)
        ).scalar() or 0
        s = db.execute(select(FlashcardSet).where(FlashcardSet.id == set_id)).scalar_one_or_none()
        if s:
            s.card_count = remaining

    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@cards_router.post("/{flashcard_id}/review", response_model=FlashcardOut)
def review_flashcard(
    flashcard_id: str,
    body: FlashcardReviewRequest,
    db:   Session = Depends(get_db),
    user: User    = Depends(get_current_user),
):
    card = db.execute(select(Flashcard).where(Flashcard.id == flashcard_id)).scalar_one_or_none()
    if not card:
        raise HTTPException(status_code=404, detail="Flashcard not found")
    if card.user_id != user.id:
        raise HTTPException(status_code=403, detail="Forbidden")

    result = sm2_review(
        rating=body.rating,
        ease_factor=getattr(card, "ease_factor", 2.5),
        interval=getattr(card, "interval", 0),
        repetitions=getattr(card, "repetitions", 0),
    )
    card.ease_factor   = result.ease_factor
    card.interval      = result.interval
    card.repetitions   = result.repetitions
    card.due_date      = result.due_date
    card.last_reviewed = datetime.now(timezone.utc)

    if result.repetitions == 0:
        card.status = "new"
    elif result.repetitions < 3:
        card.status = "learning"
    else:
        card.status = "mastered"

    db.commit()
    db.refresh(card)

    try:
        if card.repetitions % 5 == 0 or card.repetitions == 1:
            from app.services.activity_service import log_activity, ACT_FLASHCARD_REVIEWED
            labels = ["Again", "Hard", "Good", "Easy"]
            log_activity(
                db, user.id, ACT_FLASHCARD_REVIEWED,
                f"Reviewed flashcard (rating: {labels[body.rating]})",
                {"rating": body.rating, "repetitions": card.repetitions},
            )
    except Exception:
        pass

    return FlashcardOut.model_validate(card)


@cards_router.get("/due", response_model=list[FlashcardOut])
def get_due_flashcards(
    db:   Session = Depends(get_db),
    user: User    = Depends(get_current_user),
):
    now = datetime.now(timezone.utc)
    cards = (
        db.execute(
            select(Flashcard).where(
                Flashcard.user_id == user.id,
                (Flashcard.due_date == None) | (Flashcard.due_date <= now),
            ).order_by(Flashcard.due_date.asc().nullsfirst())
        )
        .scalars().all()
    )
    return [FlashcardOut.model_validate(c) for c in cards]


@cards_router.get("/stats", response_model=FlashcardStats)
def get_flashcard_stats(
    db:   Session = Depends(get_db),
    user: User    = Depends(get_current_user),
):
    now = datetime.now(timezone.utc)

    total = db.execute(
        select(func.count(Flashcard.id)).where(Flashcard.user_id == user.id)
    ).scalar_one()

    due_today = db.execute(
        select(func.count(Flashcard.id)).where(
            Flashcard.user_id == user.id,
            (Flashcard.due_date == None) | (Flashcard.due_date <= now),
        )
    ).scalar_one()

    mastered = db.execute(
        select(func.count(Flashcard.id)).where(
            Flashcard.user_id == user.id, Flashcard.status == "mastered"
        )
    ).scalar_one()

    learning = db.execute(
        select(func.count(Flashcard.id)).where(
            Flashcard.user_id == user.id, Flashcard.status == "learning"
        )
    ).scalar_one()

    new_count = db.execute(
        select(func.count(Flashcard.id)).where(
            Flashcard.user_id == user.id, Flashcard.status == "new"
        )
    ).scalar_one()

    return FlashcardStats(
        total=total, due_today=due_today, mastered=mastered,
        learning=learning, new=new_count,
        streak_days=_get_streak_days(db, user.id),
    )


def _get_streak_days(db: Session, user_id: str) -> int:
    try:
        from app.services.activity_service import get_streak
        return get_streak(db, user_id)["current_streak"]
    except Exception:
        return 0


# ── Backward-compat alias: single combined router for registration ─────────────
# main.py registers cards_router; sets_router must also be registered
router = cards_router
