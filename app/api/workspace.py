"""
app/api/workspace.py

Document workspace endpoints — all generation scoped to document_id.

Routes (all prefixed /api/workspace):
  GET  /workspace/:doc_id/status           — what content exists for this document
  POST /workspace/:doc_id/summary          — generate (or load existing) summary
  GET  /workspace/:doc_id/summary          — get existing summary (404 if none)
  DELETE /workspace/:doc_id/summary        — delete summary (allow regeneration)

  POST /workspace/:doc_id/quiz             — generate quiz  (body: {count})
  GET  /workspace/:doc_id/quiz             — get latest quiz with its questions
  POST /workspace/:doc_id/quiz/:quiz_id/attempt  — record a quiz attempt

  POST /workspace/:doc_id/study-guide      — generate (or load existing) study guide
  GET  /workspace/:doc_id/study-guide      — get existing study guide
  DELETE /workspace/:doc_id/study-guide    — delete study guide

  GET  /workspace/:doc_id/flashcard-set    — get the flashcard set for this document (if any)
"""
from __future__ import annotations

import json
import logging
from uuid import uuid4

from fastapi import APIRouter, Body, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.document import Document
from app.models.flashcard import FlashcardSet
from app.models.study_content import Quiz, QuizAttempt, QuizQuestion, StudyGuide, Summary
from app.models.user import User
from app.utils.plan_gate import require_feature

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspace", tags=["Workspace"])


# ── Helpers ────────────────────────────────────────────────────────────────────

def _get_doc(doc_id: str, user: User, db: Session) -> Document:
    doc = db.execute(select(Document).where(Document.id == doc_id)).scalar_one_or_none()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    if doc.user_id != user.id:
        raise HTTPException(status_code=403, detail="Forbidden")
    return doc

def _get_text(doc: Document) -> str:
    text = getattr(doc, "extracted_text", None) or ""
    text = text.strip()
    if not text:
        raise HTTPException(
            status_code=422,
            detail="This document has no extracted text. Re-extract it first.",
        )
    return text


def _summary_out(s: Summary) -> dict:
    return {
        "id":              s.id,
        "document_id":     s.document_id,
        "overview":        s.overview,
        "key_concepts":    s.key_concepts,
        "important_facts": s.important_facts,
        "exam_tips":       s.exam_tips,
        "created_at":      s.created_at.isoformat() if s.created_at else None,
    }


def _guide_out(g: StudyGuide) -> dict:
    return {
        "id":              g.id,
        "document_id":     g.document_id,
        "key_concepts":    g.key_concepts,
        "definitions":     g.definitions,
        "important_facts": g.important_facts,
        "exam_questions":  g.exam_questions,
        "memory_aids":     g.memory_aids,
        "created_at":      g.created_at.isoformat() if g.created_at else None,
    }


def _quiz_out(q: Quiz) -> dict:
    return {
        "id":             q.id,
        "document_id":    q.document_id,
        "title":          q.title,
        "question_count": q.question_count,
        "created_at":     q.created_at.isoformat() if q.created_at else None,
        "questions": [
            {
                "id":            qq.id,
                "question":      qq.question,
                "options":       qq.options,
                "correct_index": qq.correct_index,
                "explanation":   qq.explanation,
            }
            for qq in q.questions
        ],
    }


# ── Status ─────────────────────────────────────────────────────────────────────

@router.get("/{doc_id}/status")
def get_workspace_status(
    doc_id: str,
    db:     Session = Depends(get_db),
    user:   User    = Depends(get_current_user),
):
    """Return which generated content exists for this document."""
    _get_doc(doc_id, user, db)

    has_summary = db.execute(
        select(Summary.id).where(Summary.document_id == doc_id)
    ).scalar_one_or_none() is not None

    latest_quiz = db.execute(
        select(Quiz).where(Quiz.document_id == doc_id, Quiz.user_id == user.id)
        .order_by(Quiz.created_at.desc())
    ).scalars().first()

    has_study_guide = db.execute(
        select(StudyGuide.id).where(StudyGuide.document_id == doc_id)
    ).scalar_one_or_none() is not None

    flashcard_set = db.execute(
        select(FlashcardSet).where(
            FlashcardSet.document_id == doc_id,
            FlashcardSet.user_id == user.id,
        ).order_by(FlashcardSet.created_at.desc())
    ).scalars().first()

    return {
        "document_id":      doc_id,
        "has_summary":      has_summary,
        "has_quiz":         latest_quiz is not None,
        "quiz_question_count": latest_quiz.question_count if latest_quiz else 0,
        "quiz_id":          latest_quiz.id if latest_quiz else None,
        "has_study_guide":  has_study_guide,
        "has_flashcards":   flashcard_set is not None,
        "flashcard_count":  flashcard_set.card_count if flashcard_set else 0,
        "flashcard_set_id": flashcard_set.id if flashcard_set else None,
    }


# ── Summary ────────────────────────────────────────────────────────────────────

@router.get("/{doc_id}/summary")
def get_summary(
    doc_id: str,
    db:     Session = Depends(get_db),
    user:   User    = Depends(get_current_user),
):
    _get_doc(doc_id, user, db)
    s = db.execute(select(Summary).where(Summary.document_id == doc_id)).scalar_one_or_none()
    if not s:
        raise HTTPException(status_code=404, detail="No summary yet")
    return _summary_out(s)


@router.post("/{doc_id}/summary", status_code=status.HTTP_201_CREATED)
def generate_summary_endpoint(
    doc_id: str,
    force:  bool    = False,
    db:     Session = Depends(get_db),
    user:   User    = Depends(get_current_user),
):
    """
    Generate a summary for this document.
    If one already exists and force=False, return the existing one.
    """
    require_feature(user, "summary")
    doc = _get_doc(doc_id, user, db)

    existing = db.execute(select(Summary).where(Summary.document_id == doc_id)).scalar_one_or_none()
    if existing and not force:
        return _summary_out(existing)

    text = _get_text(doc)

    try:
        from app.services.ai_service import generate_summary as ai_summary
        data = ai_summary(text)
    except Exception as exc:
        logger.exception("Summary generation failed")
        raise HTTPException(status_code=502, detail=f"AI generation failed: {exc}")

    if existing and force:
        existing.overview             = data["overview"]
        existing.key_concepts         = data["key_concepts"]
        existing.important_facts      = data["important_facts"]
        existing.exam_tips            = data["exam_tips"]
        db.commit()
        db.refresh(existing)
        return _summary_out(existing)

    s = Summary(
        id          = str(uuid4()),
        document_id = doc_id,
        user_id     = user.id,
        overview    = data["overview"],
    )
    s.key_concepts    = data["key_concepts"]
    s.important_facts = data["important_facts"]
    s.exam_tips       = data["exam_tips"]
    db.add(s)
    db.commit()
    db.refresh(s)
    logger.info("Summary created for doc %s", doc_id)
    return _summary_out(s)


@router.delete("/{doc_id}/summary", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_summary(
    doc_id: str,
    db:     Session = Depends(get_db),
    user:   User    = Depends(get_current_user),
) -> Response:
    _get_doc(doc_id, user, db)
    s = db.execute(select(Summary).where(Summary.document_id == doc_id)).scalar_one_or_none()
    if s:
        db.delete(s)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ── Quiz ───────────────────────────────────────────────────────────────────────

@router.get("/{doc_id}/quiz")
def get_quiz(
    doc_id: str,
    db:     Session = Depends(get_db),
    user:   User    = Depends(get_current_user),
):
    _get_doc(doc_id, user, db)
    q = db.execute(
        select(Quiz)
        .where(Quiz.document_id == doc_id, Quiz.user_id == user.id)
        .order_by(Quiz.created_at.desc())
    ).scalars().first()
    if not q:
        raise HTTPException(status_code=404, detail="No quiz yet")
    return _quiz_out(q)


@router.post("/{doc_id}/quiz", status_code=status.HTTP_201_CREATED)
def generate_quiz_endpoint(
    doc_id: str,
    body:   dict    = Body(default={"count": 10}),
    db:     Session = Depends(get_db),
    user:   User    = Depends(get_current_user),
):
    require_feature(user, "quiz")
    doc  = _get_doc(doc_id, user, db)
    text = _get_text(doc)
    count = int(body.get("count", 10))

    try:
        from app.services.ai_service import generate_quiz as ai_quiz
        raw_qs = ai_quiz(text, count=count)
    except Exception as exc:
        logger.exception("Quiz generation failed")
        raise HTTPException(status_code=502, detail=f"AI generation failed: {exc}")

    if not raw_qs:
        raise HTTPException(status_code=502, detail="AI returned no questions")

    quiz = Quiz(
        id             = str(uuid4()),
        document_id    = doc_id,
        user_id        = user.id,
        title          = f"{doc.title} — Quiz",
        question_count = len(raw_qs),
    )
    db.add(quiz)
    db.flush()

    for q in raw_qs:
        qq = QuizQuestion(
            id            = str(uuid4()),
            quiz_id       = quiz.id,
            question      = q["question"],
            correct_index = q["correct_index"],
            explanation   = q.get("explanation", ""),
        )
        qq.options = q["options"]
        db.add(qq)

    db.commit()
    db.refresh(quiz)
    logger.info("Quiz created for doc %s: %d questions", doc_id, len(raw_qs))
    return _quiz_out(quiz)


@router.post("/{doc_id}/quiz/{quiz_id}/attempt", status_code=status.HTTP_201_CREATED)
def record_attempt(
    doc_id:  str,
    quiz_id: str,
    body:    dict    = Body(...),
    db:      Session = Depends(get_db),
    user:    User    = Depends(get_current_user),
):
    """Record a quiz attempt. body: {score, total}"""
    _get_doc(doc_id, user, db)
    q = db.execute(select(Quiz).where(Quiz.id == quiz_id)).scalar_one_or_none()
    if not q or q.document_id != doc_id:
        raise HTTPException(status_code=404, detail="Quiz not found")

    attempt = QuizAttempt(
        id          = str(uuid4()),
        quiz_id     = quiz_id,
        document_id = doc_id,
        user_id     = user.id,
        score       = int(body.get("score", 0)),
        total       = int(body.get("total", 0)),
    )
    db.add(attempt)
    db.commit()
    db.refresh(attempt)
    return {
        "id":         attempt.id,
        "score":      attempt.score,
        "total":      attempt.total,
        "created_at": attempt.created_at.isoformat() if attempt.created_at else None,
    }


# ── Study Guide ────────────────────────────────────────────────────────────────

@router.get("/{doc_id}/study-guide")
def get_study_guide(
    doc_id: str,
    db:     Session = Depends(get_db),
    user:   User    = Depends(get_current_user),
):
    _get_doc(doc_id, user, db)
    g = db.execute(select(StudyGuide).where(StudyGuide.document_id == doc_id)).scalar_one_or_none()
    if not g:
        raise HTTPException(status_code=404, detail="No study guide yet")
    return _guide_out(g)


@router.post("/{doc_id}/study-guide", status_code=status.HTTP_201_CREATED)
def generate_study_guide_endpoint(
    doc_id: str,
    force:  bool    = False,
    db:     Session = Depends(get_db),
    user:   User    = Depends(get_current_user),
):
    require_feature(user, "study_guide")
    doc = _get_doc(doc_id, user, db)

    existing = db.execute(select(StudyGuide).where(StudyGuide.document_id == doc_id)).scalar_one_or_none()
    if existing and not force:
        return _guide_out(existing)

    text = _get_text(doc)

    try:
        from app.services.ai_service import generate_study_guide as ai_guide
        data = ai_guide(text)
    except Exception as exc:
        logger.exception("Study guide generation failed")
        raise HTTPException(status_code=502, detail=f"AI generation failed: {exc}")

    if existing and force:
        existing.key_concepts    = data["key_concepts"]
        existing.definitions     = data["definitions"]
        existing.important_facts = data["important_facts"]
        existing.exam_questions  = data["exam_questions"]
        existing.memory_aids     = data["memory_aids"]
        db.commit()
        db.refresh(existing)
        return _guide_out(existing)

    g = StudyGuide(
        id          = str(uuid4()),
        document_id = doc_id,
        user_id     = user.id,
    )
    g.key_concepts    = data["key_concepts"]
    g.definitions     = data["definitions"]
    g.important_facts = data["important_facts"]
    g.exam_questions  = data["exam_questions"]
    g.memory_aids     = data["memory_aids"]
    db.add(g)
    db.commit()
    db.refresh(g)
    logger.info("Study guide created for doc %s", doc_id)
    return _guide_out(g)


@router.delete("/{doc_id}/study-guide", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_study_guide(
    doc_id: str,
    db:     Session = Depends(get_db),
    user:   User    = Depends(get_current_user),
) -> Response:
    _get_doc(doc_id, user, db)
    g = db.execute(select(StudyGuide).where(StudyGuide.document_id == doc_id)).scalar_one_or_none()
    if g:
        db.delete(g)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ── Flashcard set for document ─────────────────────────────────────────────────

@router.get("/{doc_id}/flashcard-set")
def get_document_flashcard_set(
    doc_id: str,
    db:     Session = Depends(get_db),
    user:   User    = Depends(get_current_user),
):
    _get_doc(doc_id, user, db)
    fs = db.execute(
        select(FlashcardSet)
        .where(FlashcardSet.document_id == doc_id, FlashcardSet.user_id == user.id)
        .order_by(FlashcardSet.created_at.desc())
    ).scalars().first()
    if not fs:
        raise HTTPException(status_code=404, detail="No flashcard set yet")
    return {
        "id":         fs.id,
        "document_id": fs.document_id,
        "title":      fs.title,
        "card_count": fs.card_count,
        "created_at": fs.created_at.isoformat() if fs.created_at else None,
    }
