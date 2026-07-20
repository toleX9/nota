"""
app/api/documents.py

Document upload, list, get, delete + OCR re-extract endpoint.
Activity is logged for every mutating action.
"""
from __future__ import annotations

import logging
import os
from typing import Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.deps import get_current_user, get_current_user_id
from app.models.document import Document
from app.models.user import User
from app.schemas.document import DocumentCreate, DocumentOut
from app.services.s3_client import sanitize_filename

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/documents", tags=["Documents"])


# ─────────────────────────────────────────────────────────────────────────────
# Upload
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/upload", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
def upload_and_register_document(
    file: UploadFile = File(...),
    title: str = Form(...),
    course: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
    user: User = Depends(get_current_user),
) -> DocumentOut:
    """
    Upload a document to local storage and register it in the database.
    Runs unified text extraction (PDF, images/OCR, DOCX, PPTX, XLSX, CSV, TXT/MD).
    """
    settings = get_settings()

    title = title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="Title is required")

    # ── Plan gate: free users limited to 2 documents ─────────────────────────
    from app.utils.plan_gate import require_doc_slot
    from sqlalchemy import func as sqlfunc
    doc_count = db.execute(
        select(sqlfunc.count(Document.id)).where(Document.user_id == user.id)
    ).scalar() or 0
    require_doc_slot(user, doc_count)

    safe_name    = sanitize_filename(file.filename or "uploaded_file")
    key          = f"{user_id}/{uuid4()}_{safe_name}"
    content_type = file.content_type or "application/octet-stream"

    logger.info("[upload] user=%s  file=%s  mime=%s", user_id, file.filename, content_type)

    # Measure file size
    file.file.seek(0, 2)
    size_bytes = file.file.tell()
    file.file.seek(0)

    # Save to disk
    upload_dir = os.path.join(os.getcwd(), os.getenv("UPLOAD_DIR", "uploads"))
    os.makedirs(os.path.join(upload_dir, user_id), exist_ok=True)
    file_path = os.path.join(upload_dir, key)

    try:
        content = file.file.read()
        with open(file_path, "wb") as fh:
            fh.write(content)
        logger.info("[upload] written to disk: %s (%d bytes)", file_path, size_bytes)
    except Exception as exc:
        logger.exception("[upload] disk write failed")
        raise HTTPException(status_code=500, detail=f"Failed to save file: {exc}")

    # Extract text
    extracted_text = ""
    ocr_used = False
    try:
        from app.services.document_parser import extract_text as _extract
        extracted_text = _extract(file_path, mime_type=content_type)
        # Detect if OCR was the extraction path (image or likely scanned PDF)
        is_image = content_type.startswith("image/") or safe_name.lower().rsplit(".", 1)[-1] in (
            "jpg", "jpeg", "png", "webp", "bmp", "tiff"
        )
        ocr_used = is_image
        logger.info("[upload] extracted %d chars (ocr=%s)", len(extracted_text), ocr_used)
    except Exception as exc:
        logger.warning("[upload] text extraction failed: %s", exc)

    file_url = f"{settings.BASE_URL}/{os.getenv('UPLOAD_DIR', 'uploads')}/{key}"

    doc = Document(
        user_id=user.id,
        title=title,
        file_url=file_url,
        course=(course.strip() if course else None),
        status="ready",
        size_bytes=size_bytes,
        version=1,
        extracted_text=extracted_text,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    # Log activity
    from app.services.activity_service import log_activity, ACT_DOCUMENT_UPLOADED, ACT_OCR_COMPLETED
    log_activity(
        db, user.id,
        ACT_DOCUMENT_UPLOADED,
        f"Uploaded {title}",
        {"document_title": title, "filename": file.filename, "size_bytes": size_bytes},
    )
    if ocr_used and extracted_text:
        log_activity(
            db, user.id,
            ACT_OCR_COMPLETED,
            f"OCR completed for {title}",
            {"document_title": title, "chars_extracted": len(extracted_text)},
        )

    # Background vector indexing
    if extracted_text:
        try:
            import threading
            from app.services.vector_service import index_document as _vi
            threading.Thread(
                target=_vi,
                kwargs=dict(document_id=doc.id, user_id=user.id,
                            document_text=extracted_text, document_title=title),
                daemon=True,
            ).start()
        except Exception as _exc:
            logger.warning("[upload] vector indexing failed to start: %s", _exc)

    return DocumentOut.model_validate(doc)


# ─────────────────────────────────────────────────────────────────────────────
# List / Get
# ─────────────────────────────────────────────────────────────────────────────

@router.get("", response_model=list[DocumentOut])
def list_documents(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[DocumentOut]:
    docs = (
        db.execute(
            select(Document)
            .where(Document.user_id == user.id)
            .order_by(Document.uploaded_at.desc())
        )
        .scalars().all()
    )
    return [DocumentOut.model_validate(d) for d in docs]


@router.post("", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
def register_document(
    payload: DocumentCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DocumentOut:
    """Register a document that was uploaded directly to object storage."""
    title = payload.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="Title is required")

    doc = Document(
        user_id=user.id, title=title,
        file_url=payload.file_url.strip(),
        course=(payload.course.strip() if payload.course else None),
        status="processing",
        pages=payload.pages, size_bytes=payload.size_bytes,
        version=payload.version or 1,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return DocumentOut.model_validate(doc)


@router.get("/{document_id}", response_model=DocumentOut)
def get_document(
    document_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DocumentOut:
    doc = db.execute(select(Document).where(Document.id == document_id)).scalar_one_or_none()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    if doc.user_id != user.id:
        raise HTTPException(status_code=403, detail="Forbidden")
    return DocumentOut.model_validate(doc)


# ─────────────────────────────────────────────────────────────────────────────
# Delete
# ─────────────────────────────────────────────────────────────────────────────

@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_document(
    document_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    doc = db.execute(select(Document).where(Document.id == document_id)).scalar_one_or_none()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    if doc.user_id != user.id:
        raise HTTPException(status_code=403, detail="Forbidden")

    doc_title = doc.title

    # Remove file from disk
    try:
        upload_dir = os.path.join(os.getcwd(), os.getenv("UPLOAD_DIR", "uploads"))
        path_part  = doc.file_url.split("/uploads/", 1)[-1] if "/uploads/" in doc.file_url else None
        if path_part:
            fp = os.path.join(upload_dir, path_part)
            if os.path.exists(fp):
                os.remove(fp)
                logger.info("[delete] removed file: %s", fp)
    except Exception as exc:
        logger.warning("[delete] could not remove file: %s", exc)

    # Cascade: remove dependent rows (DB cascade handles most; explicit for safety)
    try:
        from app.models.qa_models import StudySession, StudyMessage
        from app.models.flashcard import Flashcard as FC
        from sqlalchemy import delete as _del

        sess_ids = [r.id for r in db.execute(
            select(StudySession).where(StudySession.document_id == document_id)
        ).scalars().all()]

        if sess_ids:
            db.execute(_del(StudyMessage).where(StudyMessage.session_id.in_(sess_ids)))
        db.execute(_del(StudySession).where(StudySession.document_id == document_id))
        db.execute(_del(FC).where(FC.document_id == document_id))

        try:
            db.execute(text("DELETE FROM vector_meta WHERE document_id = :did"), {"did": document_id})
        except Exception:
            pass

        db.flush()
    except Exception as exc:
        logger.warning("[delete] cascade cleanup warning: %s", exc)

    db.delete(doc)
    db.commit()

    # Log activity (after commit so the doc row is gone)
    from app.services.activity_service import log_activity, ACT_DOCUMENT_DELETED
    log_activity(
        db, user.id,
        ACT_DOCUMENT_DELETED,
        f"Deleted {doc_title}",
        {"document_title": doc_title},
    )

    logger.info("[delete] doc %s deleted for user %s", document_id, user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ─────────────────────────────────────────────────────────────────────────────
# OCR Re-extract (for documents uploaded before OCR was implemented)
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/{document_id}/reextract", response_model=DocumentOut)
def reextract_document(
    document_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DocumentOut:
    """
    Re-run text extraction on an existing document.
    Use this for documents uploaded before OCR/extraction was implemented.
    """
    doc = db.execute(select(Document).where(Document.id == document_id)).scalar_one_or_none()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    if doc.user_id != user.id:
        raise HTTPException(status_code=403, detail="Forbidden")

    upload_dir = os.path.join(os.getcwd(), os.getenv("UPLOAD_DIR", "uploads"))
    path_part  = doc.file_url.split("/uploads/", 1)[-1] if "/uploads/" in doc.file_url else None
    if not path_part:
        raise HTTPException(status_code=422, detail="Cannot resolve file path from stored URL.")

    file_path = os.path.join(upload_dir, path_part)
    if not os.path.exists(file_path):
        raise HTTPException(
            status_code=422,
            detail=f"File not found on disk at {file_path}. The original file may have been deleted.",
        )

    try:
        from app.services.document_parser import extract_text as _extract
        extracted_text = _extract(file_path)
        logger.info("[reextract] %d chars extracted for doc %s", len(extracted_text), document_id)
    except Exception as exc:
        logger.exception("[reextract] extraction failed")
        raise HTTPException(status_code=500, detail=f"Extraction failed: {exc}")

    if not extracted_text or not extracted_text.strip():
        raise HTTPException(
            status_code=422,
            detail="Could not extract any text from this document. "
                   "If it is a scanned image or photo, make sure your Gemini API key is configured.",
        )

    doc.extracted_text = extracted_text.strip()
    doc.status = "ready"
    db.commit()
    db.refresh(doc)

    from app.services.activity_service import log_activity, ACT_OCR_COMPLETED
    log_activity(
        db, user.id,
        ACT_OCR_COMPLETED,
        f"Text re-extracted for {doc.title}",
        {"document_title": doc.title, "chars_extracted": len(doc.extracted_text)},
    )

    # Kick off re-indexing in background
    try:
        import threading
        from app.services.vector_service import index_document as _vi
        threading.Thread(
            target=_vi,
            kwargs=dict(document_id=doc.id, user_id=user.id,
                        document_text=doc.extracted_text, document_title=doc.title,
                        force=True),
            daemon=True,
        ).start()
    except Exception:
        pass

    return DocumentOut.model_validate(doc)
