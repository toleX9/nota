"""
app/api/cloudinary_routes.py

Cloudinary media pipeline endpoints.

POST /api/upload/image   — upload image → Cloudinary study-notes/images/
POST /api/upload/pdf     — upload PDF   → Cloudinary study-notes/pdfs/ (resource_type=image
                           so page-to-image transformations work), run page OCR, store text
POST /api/upload/avatar  — upload user avatar → Cloudinary avatars/
POST /api/extract/image  — fetch image by URL, OCR it, write back to document

Hard rules enforced:
  - Always store both cloudinary_public_id AND cloudinary_url on the DB record
  - Never reconstruct a URL from just a public_id
  - Credentials stay server-side; cloud_name is the only public value
  - Cloudinary stores media only — all metadata stays in the DB
"""
from __future__ import annotations

import io
import logging
import os
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.document import Document
from app.models.user import User
from app.schemas.document import CloudinaryUploadResponse, ExtractImageResponse, DocumentOut
from app.schemas.user import UserOut
from app.services.cloudinary_service import (
    cloudinary_available,
    upload_image,
    upload_raw,
    delete_asset,
    avatar_url,
    pdf_page_image_url,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Cloudinary"])


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _require_cloudinary() -> None:
    if not cloudinary_available():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Cloudinary is not configured on this server. "
                "Set CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY, and "
                "CLOUDINARY_API_SECRET in the backend environment."
            ),
        )


def _fetch_url_bytes(url: str) -> bytes:
    """Download content from a URL; raise 422 on failure."""
    try:
        resp = httpx.get(url, follow_redirects=True, timeout=30.0)
        resp.raise_for_status()
        return resp.content
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Could not fetch image from URL: {exc}",
        )


def _run_ocr(image_bytes: bytes, label: str = "") -> str:
    """Delegate OCR to the existing document_parser pipeline."""
    from app.services.document_parser import _ocr_image_bytes  # type: ignore
    return _ocr_image_bytes(image_bytes, label)


# ─────────────────────────────────────────────────────────────────────────────
# Phase 2 — Image upload
# ─────────────────────────────────────────────────────────────────────────────

@router.post(
    "/upload/image",
    response_model=CloudinaryUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload an image to Cloudinary and optionally attach to a document",
)
async def upload_image_endpoint(
    file: UploadFile = File(...),
    document_id: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CloudinaryUploadResponse:
    """
    Accepts multipart/form-data with:
      - file        : image file (image/*)
      - document_id : optional — if provided, stores public_id + secure_url on the document

    Returns { public_id, secure_url, width, height }.
    """
    _require_cloudinary()

    content_type = file.content_type or ""
    if not content_type.startswith("image/"):
        raise HTTPException(
            status_code=422,
            detail=f"Expected an image file, got content-type '{content_type}'.",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=422, detail="Uploaded file is empty.")

    try:
        asset = upload_image(
            source=raw_bytes,
            folder="study-notes/images",
        )
    except Exception as exc:
        logger.exception("[cloudinary/upload-image] upload failed")
        raise HTTPException(status_code=500, detail=f"Cloudinary upload failed: {exc}")

    # Optionally attach to an existing document
    if document_id:
        doc = db.execute(
            select(Document).where(Document.id == document_id)
        ).scalar_one_or_none()
        if doc and doc.user_id == user.id:
            doc.cloudinary_public_id = asset.public_id
            doc.cloudinary_url       = asset.secure_url
            db.commit()
            logger.info(
                "[cloudinary/upload-image] attached to document %s", document_id
            )

    return CloudinaryUploadResponse(
        public_id=asset.public_id,
        secure_url=asset.secure_url,
        width=asset.width,
        height=asset.height,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Phase 3 — OCR extraction from a Cloudinary image URL
# ─────────────────────────────────────────────────────────────────────────────

@router.post(
    "/extract/image",
    response_model=ExtractImageResponse,
    summary="OCR-extract text from an image URL and optionally persist to a document",
)
async def extract_image_endpoint(
    image_url: str = Form(...),
    document_id: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ExtractImageResponse:
    """
    Accepts multipart/form-data with:
      - image_url   : secure_url of the already-uploaded Cloudinary image
      - document_id : optional — if provided, writes extracted_text back to the document

    Reuses the existing Gemini Vision → pytesseract OCR pipeline.
    Returns { extracted_text, document_id }.
    """
    image_bytes = _fetch_url_bytes(image_url)
    extracted_text = _run_ocr(image_bytes, label=image_url)

    if document_id:
        doc = db.execute(
            select(Document).where(Document.id == document_id)
        ).scalar_one_or_none()
        if doc and doc.user_id == user.id:
            doc.extracted_text = extracted_text
            doc.status         = "ready"
            db.commit()

            # Re-index in background
            if extracted_text:
                try:
                    import threading
                    from app.services.vector_service import index_document as _vi
                    threading.Thread(
                        target=_vi,
                        kwargs=dict(
                            document_id=doc.id,
                            user_id=user.id,
                            document_text=extracted_text,
                            document_title=doc.title,
                            force=True,
                        ),
                        daemon=True,
                    ).start()
                except Exception as exc:
                    logger.warning("[cloudinary/extract] re-index failed: %s", exc)

            logger.info(
                "[cloudinary/extract] wrote %d chars to document %s",
                len(extracted_text), document_id,
            )

    return ExtractImageResponse(
        extracted_text=extracted_text,
        document_id=document_id,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Phase 5 — PDF upload → page OCR pipeline
# ─────────────────────────────────────────────────────────────────────────────

@router.post(
    "/upload/pdf",
    response_model=DocumentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a PDF to Cloudinary, OCR every page, store on a new document record",
)
async def upload_pdf_endpoint(
    file: UploadFile = File(...),
    title: str = Form(...),
    course: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DocumentOut:
    """
    Full Cloudinary PDF pipeline:
      1. Upload PDF to Cloudinary study-notes/pdfs/ with resource_type="image"
         (required for Cloudinary page-to-image transformations)
      2. Use Cloudinary pg_{n} URL transform to get each page as JPEG
      3. Pipe each page image through the same OCR route logic
      4. Concatenate all pages' text, store on the Document record
      5. Trigger background vector indexing

    Returns the created DocumentOut.
    """
    _require_cloudinary()

    content_type = file.content_type or ""
    filename = file.filename or "document.pdf"
    if not (
        filename.lower().endswith(".pdf")
        or content_type == "application/pdf"
    ):
        raise HTTPException(
            status_code=422,
            detail="Expected a PDF file.",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=422, detail="Uploaded file is empty.")

    title = (title or filename).strip()

    # ── Step 1: Upload to Cloudinary as resource_type="image" so that
    #           the pg_{n} transformation works for page extraction.
    # ──────────────────────────────────────────────────────────────────
    try:
        asset = upload_image(
            source=raw_bytes,
            folder="study-notes/pdfs",
        )
    except Exception as exc:
        logger.exception("[cloudinary/upload-pdf] Cloudinary upload failed")
        raise HTTPException(
            status_code=500,
            detail=f"Cloudinary upload failed: {exc}",
        )

    # ── Step 2: Determine page count using PyMuPDF on the in-memory bytes
    # ──────────────────────────────────────────────────────────────────
    page_count = 1
    try:
        import fitz  # PyMuPDF
        with fitz.open(stream=raw_bytes, filetype="pdf") as pdf_doc:
            page_count = len(pdf_doc)
        logger.info("[cloudinary/upload-pdf] detected %d pages", page_count)
    except Exception as exc:
        logger.warning("[cloudinary/upload-pdf] page count detection failed: %s", exc)

    # ── Step 3: OCR each page via Cloudinary pg_{n} URL → reuse _run_ocr
    # ──────────────────────────────────────────────────────────────────
    page_texts: list[str] = []
    for page_num in range(1, page_count + 1):
        page_url = pdf_page_image_url(asset.secure_url, page=page_num)
        try:
            page_bytes = _fetch_url_bytes(page_url)
            page_text  = _run_ocr(page_bytes, label=f"{title} p.{page_num}")
            if page_text:
                page_texts.append(f"[Page {page_num}]\n{page_text}")
            logger.info(
                "[cloudinary/upload-pdf] page %d: %d chars", page_num, len(page_text)
            )
        except Exception as exc:
            logger.warning(
                "[cloudinary/upload-pdf] page %d OCR failed: %s", page_num, exc
            )

    extracted_text = "\n\n".join(page_texts).strip()
    logger.info(
        "[cloudinary/upload-pdf] total extracted: %d chars from %d pages",
        len(extracted_text), page_count,
    )

    # ── Step 4: Create Document record with both file_url and cloudinary_url
    # ──────────────────────────────────────────────────────────────────
    doc = Document(
        user_id              = user.id,
        title                = title,
        file_url             = asset.secure_url,   # canonical URL is the Cloudinary one
        course               = (course.strip() if course else None),
        status               = "ready",
        pages                = page_count,
        size_bytes           = len(raw_bytes),
        version              = 1,
        extracted_text       = extracted_text or None,
        cloudinary_public_id = asset.public_id,
        cloudinary_url       = asset.secure_url,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    # ── Step 5: Activity log + background vector indexing
    # ──────────────────────────────────────────────────────────────────
    try:
        from app.services.activity_service import (
            log_activity,
            ACT_DOCUMENT_UPLOADED,
            ACT_OCR_COMPLETED,
        )
        log_activity(
            db, user.id,
            ACT_DOCUMENT_UPLOADED,
            f"Uploaded {title} (Cloudinary PDF pipeline)",
            {"document_title": title, "pages": page_count, "size_bytes": len(raw_bytes)},
        )
        if extracted_text:
            log_activity(
                db, user.id,
                ACT_OCR_COMPLETED,
                f"OCR completed for {title} ({page_count} pages)",
                {"document_title": title, "chars_extracted": len(extracted_text)},
            )
    except Exception as exc:
        logger.warning("[cloudinary/upload-pdf] activity log failed: %s", exc)

    if extracted_text:
        try:
            import threading
            from app.services.vector_service import index_document as _vi
            threading.Thread(
                target=_vi,
                kwargs=dict(
                    document_id   = doc.id,
                    user_id       = user.id,
                    document_text = extracted_text,
                    document_title= title,
                ),
                daemon=True,
            ).start()
        except Exception as exc:
            logger.warning("[cloudinary/upload-pdf] vector indexing failed: %s", exc)

    return DocumentOut.model_validate(doc)


# ─────────────────────────────────────────────────────────────────────────────
# Phase 1 — Avatar upload
# ─────────────────────────────────────────────────────────────────────────────

@router.post(
    "/upload/avatar",
    response_model=UserOut,
    summary="Upload a user avatar to Cloudinary avatars/ folder",
)
async def upload_avatar_endpoint(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> UserOut:
    """
    Accepts an image file. Uploads to Cloudinary folder avatars/ with
    w_120,h_120,c_fill,g_face applied at the URL level (not re-uploaded).
    Stores public_id + secure_url on the users row.
    Deletes the previous avatar from Cloudinary if one existed.
    """
    _require_cloudinary()

    content_type = file.content_type or ""
    if not content_type.startswith("image/"):
        raise HTTPException(
            status_code=422,
            detail=f"Expected an image file, got '{content_type}'.",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=422, detail="File is empty.")

    # Delete old avatar from Cloudinary (non-fatal)
    if user.avatar_public_id:
        delete_asset(user.avatar_public_id, resource_type="image")

    try:
        asset = upload_image(
            source=raw_bytes,
            folder="avatars",
        )
    except Exception as exc:
        logger.exception("[cloudinary/avatar] upload failed")
        raise HTTPException(status_code=500, detail=f"Cloudinary upload failed: {exc}")

    # Store both fields — never reconstruct from public_id alone
    user.avatar_public_id = asset.public_id
    user.avatar_url       = asset.secure_url
    db.commit()
    db.refresh(user)

    return UserOut.model_validate(user)
