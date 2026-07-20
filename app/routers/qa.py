from __future__ import annotations

import json
import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.models.document import Document
from app.models.qa_models import StudySession, StudyMessage
from app.schemas.qa_schemas import (
    AskRequest, AskResponse, SourceChunk,
    SessionSummary, SessionDetail, MessageOut,
)
from app.services.qa_service import ask_question, extract_document_text

logger = logging.getLogger(__name__)
router = APIRouter()


# ── helpers ───────────────────────────────────────────────────────────────────

def _require_document(document_id: str, user_id: str, db: Session) -> Document:
    doc = db.execute(
        select(Document).where(Document.id == document_id)
    ).scalar_one_or_none()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    if doc.user_id != user_id:
        raise HTTPException(status_code=403, detail="Access denied.")
    return doc


def _require_session(session_id: str, user_id: str, db: Session) -> StudySession:
    sess = db.execute(
        select(StudySession).where(
            StudySession.id == session_id,
            StudySession.user_id == user_id,
        )
    ).scalar_one_or_none()
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found.")
    return sess


def _get_history(session_id: str, exclude_id: str, db: Session) -> List[dict]:
    prior = db.execute(
        select(StudyMessage)
        .where(StudyMessage.session_id == session_id, StudyMessage.id != exclude_id)
        .order_by(StudyMessage.created_at)
    ).scalars().all()
    return [{"role": m.role, "content": m.content} for m in prior]


def _resolve_session(body: AskRequest, user_id: str, db: Session) -> StudySession:
    if body.session_id:
        return _require_session(body.session_id, user_id, db)
    auto_title = (body.question[:57] + "...") if len(body.question) > 60 else body.question
    session = StudySession(
        user_id=user_id,
        document_id=body.document_id,
        title=auto_title,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


# ══════════════════════════════════════════════════════════════════════════════
# SESSIONS  (declared before /ask so FastAPI matches correctly)
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/sessions", response_model=List[SessionSummary])
def list_sessions(
    document_id: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = select(StudySession).where(StudySession.user_id == current_user.id)
    if document_id:
        q = q.where(StudySession.document_id == document_id)
    sessions = db.execute(q.order_by(StudySession.updated_at.desc())).scalars().all()
    return [
        SessionSummary(
            id=s.id,
            document_id=s.document_id,
            title=s.title,
            created_at=s.created_at,
            message_count=len(s.messages),
        )
        for s in sessions
    ]


@router.get("/sessions/{session_id}", response_model=SessionDetail)
def get_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = _require_session(session_id, current_user.id, db)
    return SessionDetail(
        id=session.id,
        document_id=session.document_id,
        title=session.title,
        created_at=session.created_at,
        messages=[
            MessageOut(id=m.id, role=m.role, content=m.content, created_at=m.created_at)
            for m in session.messages
        ],
    )


@router.delete("/sessions/{session_id}", status_code=204, response_class=Response)
def delete_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    session = _require_session(session_id, current_user.id, db)
    db.delete(session)
    db.commit()
    return Response(status_code=204)


# ══════════════════════════════════════════════════════════════════════════════
# /ask
# ══════════════════════════════════════════════════════════════════════════════

@router.post("/ask", response_model=AskResponse)
async def ask(
    body: AskRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.utils.plan_gate import require_feature
    require_feature(current_user, "ask_ai")
    doc      = _require_document(body.document_id, current_user.id, db)
    session  = _resolve_session(body, current_user.id, db)

    user_msg = StudyMessage(session_id=session.id, role="user", content=body.question)
    db.add(user_msg)
    db.commit()

    doc_text = extract_document_text(doc)
    if not doc_text:
        raise HTTPException(
            status_code=422,
            detail=(
                "This document has no extracted text. "
                "Please delete it and re-upload — text extraction runs automatically on upload."
            ),
        )

    history = _get_history(session.id, user_msg.id, db)

    try:
        answer, raw_sources = await ask_question(
            question=body.question,
            document_text=doc_text,
            document_id=body.document_id,
            history=history,
            document_title=doc.title,
            user_id=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:
        logger.exception("Unexpected error in /ask")
        raise HTTPException(status_code=502, detail="AI service error: " + str(exc))

    ai_msg = StudyMessage(session_id=session.id, role="assistant", content=answer)
    db.add(ai_msg)
    db.commit()
    db.refresh(ai_msg)

    # Log Q&A activity
    try:
        from app.services.activity_service import log_activity, ACT_QUESTION_ASKED
        log_activity(
            db, current_user.id,
            ACT_QUESTION_ASKED,
            f"Asked about {doc.title}",
            {"document_title": doc.title, "question": body.question[:120]},
        )
    except Exception:
        pass

    sources = [SourceChunk(**s) for s in raw_sources]
    return AskResponse(
        session_id=session.id,
        answer=answer,
        message_id=ai_msg.id,
        sources=sources,
    )


# ══════════════════════════════════════════════════════════════════════════════
# /stream  (SSE)
# ══════════════════════════════════════════════════════════════════════════════

@router.post("/stream")
async def stream_ask(
    body: AskRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.services.qa_service import stream_question
    from app.utils.plan_gate import require_feature
    require_feature(current_user, "ask_ai")

    doc      = _require_document(body.document_id, current_user.id, db)
    session  = _resolve_session(body, current_user.id, db)

    user_msg = StudyMessage(session_id=session.id, role="user", content=body.question)
    db.add(user_msg)
    db.commit()

    doc_text = extract_document_text(doc)
    if not doc_text:
        raise HTTPException(
            status_code=422,
            detail=(
                "This document has no extracted text. "
                "Please delete it and re-upload — text extraction runs automatically on upload."
            ),
        )

    history = _get_history(session.id, user_msg.id, db)
    sid     = session.id

    async def event_gen():
        full    = []
        try:
            async for token in stream_question(
                question=body.question,
                document_text=doc_text,
                document_id=body.document_id,
                history=history,
                document_title=doc.title,
                user_id=current_user.id,
            ):
                if token.startswith("__SOURCES__"):
                    sources_data = json.loads(token[len("__SOURCES__"):])
                    payload = json.dumps({"sources": sources_data})
                    yield "data: " + payload + "\n\n"
                else:
                    full.append(token)
                    payload = json.dumps({"token": token})
                    yield "data: " + payload + "\n\n"

            complete = "".join(full)
            ai_msg   = StudyMessage(session_id=sid, role="assistant", content=complete)
            db.add(ai_msg)
            db.commit()

            # Log Q&A activity
            try:
                from app.services.activity_service import log_activity, ACT_QUESTION_ASKED
                log_activity(
                    db, current_user.id,
                    ACT_QUESTION_ASKED,
                    f"Asked about {doc.title}",
                    {"document_title": doc.title, "question": body.question[:120]},
                )
            except Exception:
                pass

            done_payload = json.dumps({"done": True, "session_id": sid, "message_id": ai_msg.id})
            yield "data: " + done_payload + "\n\n"

        except Exception as exc:
            logger.exception("Error during stream")
            err_payload = json.dumps({"error": str(exc)})
            yield "data: " + err_payload + "\n\n"

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ══════════════════════════════════════════════════════════════════════════════
# /index  (vector indexing)
# ══════════════════════════════════════════════════════════════════════════════

@router.post("/index/{document_id}", status_code=202)
async def index_document(
    document_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc      = _require_document(document_id, current_user.id, db)
    doc_text = extract_document_text(doc)
    if not doc_text:
        raise HTTPException(status_code=422, detail="No text to index in this document.")

    try:
        from app.services.vector_service import index_document as _index
        import threading
        threading.Thread(
            target=_index,
            kwargs=dict(
                document_id=doc.id,
                user_id=current_user.id,
                document_text=doc_text,
                document_title=doc.title,
            ),
            daemon=True,
        ).start()
        return {"status": "indexing_started", "document_id": document_id}
    except ImportError:
        raise HTTPException(status_code=501, detail="Vector service not installed.")


@router.get("/index-status/{document_id}")
def index_status(
    document_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_document(document_id, current_user.id, db)
    try:
        from app.services.vector_service import is_document_indexed
        return {"document_id": document_id, "indexed": is_document_indexed(document_id)}
    except ImportError:
        return {"document_id": document_id, "indexed": False}


# ══════════════════════════════════════════════════════════════════════════════
# /conversations  — conversation history endpoints
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/conversations")
def get_conversations(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Return all Q&A sessions for the current user, newest first.
    Each entry includes: id, document_id, document_title, document_file_type,
    last_message (truncated), message_count, updated_at.
    """
    sessions = db.execute(
        select(StudySession)
        .where(StudySession.user_id == current_user.id)
        .order_by(StudySession.updated_at.desc())
    ).scalars().all()

    result = []
    for session in sessions:
        last_msg = db.execute(
            select(StudyMessage)
            .where(StudyMessage.session_id == session.id)
            .order_by(StudyMessage.created_at.desc())
        ).scalars().first()

        msg_count = db.execute(
            select(StudyMessage)
            .where(StudyMessage.session_id == session.id)
        ).scalars().all()

        doc = db.execute(
            select(Document).where(Document.id == session.document_id)
        ).scalar_one_or_none()

        if doc:
            content = last_msg.content if last_msg else ""
            result.append({
                "id":                   str(session.id),
                "document_id":          str(session.document_id),
                "document_title":       doc.title or getattr(doc, "filename", ""),
                "document_file_type":   getattr(doc, "file_type", "") or "",
                "last_message":         (content[:80] + "…") if len(content) > 80 else content,
                "message_count":        len(msg_count),
                "updated_at":           session.updated_at.isoformat() if session.updated_at else session.created_at.isoformat(),
            })

    return result


@router.get("/conversations/{conversation_id}/messages")
def get_conversation_messages(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return the full message history for a conversation (session)."""
    session = db.execute(
        select(StudySession).where(
            StudySession.id == conversation_id,
            StudySession.user_id == current_user.id,
        )
    ).scalar_one_or_none()

    if not session:
        raise HTTPException(status_code=404, detail="Conversation not found")

    messages = db.execute(
        select(StudyMessage)
        .where(StudyMessage.session_id == conversation_id)
        .order_by(StudyMessage.created_at.asc())
    ).scalars().all()

    return [
        {
            "id":         str(m.id),
            "role":       m.role,
            "content":    m.content,
            "created_at": m.created_at.isoformat(),
        }
        for m in messages
    ]


@router.get("/text-status/{document_id}")
def text_status(
    document_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Check whether a document has extractable text stored in the database.
    Used by the frontend to show a warning and offer re-extraction.
    """
    doc      = _require_document(document_id, current_user.id, db)
    doc_text = extract_document_text(doc)
    return {
        "document_id": document_id,
        "has_text":    bool(doc_text),
        "char_count":  len(doc_text),
    }
