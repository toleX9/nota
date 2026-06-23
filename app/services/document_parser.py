"""
app/services/document_parser.py

Unified text extraction pipeline for all supported file types.
Entry point: extract_text(file_path, mime_type=None) -> str

Supported types:
  PDF             — PyMuPDF (digital) + OCR fallback for scanned PDFs
  Images          — Gemini Vision OCR (primary), pytesseract (fallback)
    .jpg .jpeg .png .webp .bmp .tiff
  DOCX / DOC      — python-docx
  PPTX / PPT      — python-pptx
  TXT / MD        — direct decode
  XLSX            — openpyxl
  CSV             — csv.reader

OCR strategy:
  1. Gemini Vision API (base64 image + extraction prompt)
  2. pytesseract (local, if installed)
  3. Return "" with a warning so the upload never hard-fails

Scanned PDF detection:
  After standard PyMuPDF extraction, if total text < 100 chars:
    → convert pages to images via pdf2image, run OCR on each page

All extracted text is stored in Document.extracted_text and used by
flashcard generation, Q&A, search, and summary endpoints.
"""
from __future__ import annotations

import base64
import csv
import io
import logging
import mimetypes
import os
from pathlib import Path

logger = logging.getLogger(__name__)

# Threshold below which a PDF is considered scanned / image-only
_SCANNED_PDF_THRESHOLD = 100  # characters


# ─────────────────────────────────────────────────────────────────────────────
# Public entry point
# ─────────────────────────────────────────────────────────────────────────────

def extract_text(file_path: str, mime_type: str | None = None) -> str:
    """
    Extract plain text from file_path.
    Detects format by extension (and mime_type hint if provided).
    Never raises — returns "" on any unrecoverable error.
    """
    path = Path(file_path)
    if not path.exists():
        logger.warning("[extract_text] file not found: %s", file_path)
        return ""

    suffix = path.suffix.lower()

    # Resolve MIME if not provided
    if not mime_type:
        mime_type, _ = mimetypes.guess_type(file_path)
    mime_type = (mime_type or "").lower()

    logger.info("[extract_text] path=%s suffix=%s mime=%s", file_path, suffix, mime_type)

    try:
        # ── Images ──────────────────────────────────────────────────────────
        if suffix in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif") or \
                mime_type.startswith("image/"):
            return _extract_image_ocr(file_path)

        # ── PDF ─────────────────────────────────────────────────────────────
        if suffix == ".pdf" or mime_type == "application/pdf":
            return _extract_pdf(file_path)

        # ── DOCX / DOC ──────────────────────────────────────────────────────
        if suffix in (".docx", ".doc") or \
                mime_type in ("application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                              "application/msword"):
            return _extract_docx(file_path)

        # ── PPTX / PPT ──────────────────────────────────────────────────────
        if suffix in (".pptx", ".ppt") or \
                mime_type in ("application/vnd.openxmlformats-officedocument.presentationml.presentation",
                              "application/vnd.ms-powerpoint"):
            return _extract_pptx(file_path)

        # ── CSV ─────────────────────────────────────────────────────────────
        # NOTE: Check CSV BEFORE xlsx — on Windows, mimetypes.guess_type(".csv")
        # may return "application/vnd.ms-excel", which would match the xlsx branch.
        if suffix == ".csv" or (mime_type == "text/csv" and suffix not in (".xlsx", ".xls")):
            return _extract_csv(file_path)

        # ── XLSX / XLS ──────────────────────────────────────────────────────
        if suffix in (".xlsx", ".xls") or \
                mime_type in ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                              "application/vnd.ms-excel"):
            return _extract_xlsx(file_path)

        # ── Plain text / Markdown ────────────────────────────────────────────
        if suffix in (".txt", ".md", ".rst", ".text") or mime_type.startswith("text/"):
            return path.read_text(encoding="utf-8", errors="replace").strip()

        logger.warning("[extract_text] unsupported extension: %s", suffix)
        return ""

    except Exception as exc:
        logger.exception("[extract_text] failed for %s: %s", file_path, exc)
        return ""


# ─────────────────────────────────────────────────────────────────────────────
# PDF extraction
# ─────────────────────────────────────────────────────────────────────────────

def _extract_pdf(file_path: str) -> str:
    """
    1. Try PyMuPDF digital text extraction.
    2. If text < threshold, treat as scanned — run page-by-page OCR.
    """
    import fitz  # PyMuPDF

    text_parts: list[str] = []
    with fitz.open(file_path) as doc:
        for page in doc:
            text_parts.append(page.get_text())

    digital_text = "\n".join(text_parts).strip()

    if len(digital_text) >= _SCANNED_PDF_THRESHOLD:
        logger.info("[PDF] digital extraction OK: %d chars", len(digital_text))
        return digital_text

    # Scanned PDF — try OCR
    logger.info(
        "[PDF] only %d chars extracted — treating as scanned, running OCR",
        len(digital_text),
    )
    return _ocr_scanned_pdf(file_path) or digital_text


def _ocr_scanned_pdf(file_path: str) -> str:
    """Convert each PDF page to an image, run OCR, concatenate results."""
    try:
        from pdf2image import convert_from_path  # type: ignore
    except ImportError:
        logger.warning("[PDF OCR] pdf2image not installed — cannot OCR scanned PDF")
        return ""

    pages = []
    try:
        images = convert_from_path(file_path, dpi=200)
    except Exception as exc:
        logger.warning("[PDF OCR] convert_from_path failed: %s", exc)
        return ""

    for i, pil_image in enumerate(images):
        # Save page image to bytes buffer
        buf = io.BytesIO()
        pil_image.save(buf, format="PNG")
        page_bytes = buf.getvalue()

        page_text = _ocr_image_bytes(page_bytes, f"page {i + 1} of {file_path}")
        if page_text:
            pages.append(f"[Page {i + 1}]\n{page_text}")
        logger.info("[PDF OCR] page %d: %d chars", i + 1, len(page_text))

    result = "\n\n".join(pages).strip()
    logger.info("[PDF OCR] total: %d chars from %d pages", len(result), len(images))
    return result


# ─────────────────────────────────────────────────────────────────────────────
# Image OCR
# ─────────────────────────────────────────────────────────────────────────────

def _extract_image_ocr(file_path: str) -> str:
    """
    OCR an image file.
    Reads file bytes then delegates to _ocr_image_bytes().
    """
    with open(file_path, "rb") as f:
        image_bytes = f.read()
    logger.info("[OCR] file=%s size=%d bytes", file_path, len(image_bytes))
    return _ocr_image_bytes(image_bytes, file_path)


def _ocr_image_bytes(image_bytes: bytes, label: str = "") -> str:
    """
    OCR a raw image (bytes).
    Strategy:
      1. Gemini Vision API (base64 + extraction prompt)
      2. pytesseract fallback
      3. Return "" with warning
    """
    # ── 1. Gemini Vision ──────────────────────────────────────────────────────
    gemini_result = _gemini_vision_ocr(image_bytes, label)
    if gemini_result and gemini_result.strip():
        logger.info("[OCR] Gemini Vision success: %d chars for %s", len(gemini_result), label)
        return gemini_result.strip()

    # ── 2. pytesseract fallback ───────────────────────────────────────────────
    try:
        import pytesseract  # type: ignore
        from PIL import Image  # type: ignore

        pil_img = Image.open(io.BytesIO(image_bytes))
        text = pytesseract.image_to_string(pil_img, lang="eng")
        if text and text.strip():
            logger.info("[OCR] pytesseract success: %d chars for %s", len(text), label)
            return text.strip()
    except ImportError:
        logger.warning("[OCR] pytesseract not installed — skipping")
    except Exception as exc:
        logger.warning("[OCR] pytesseract failed for %s: %s", label, exc)

    logger.warning("[OCR] all OCR methods failed for %s", label)
    return ""


def _gemini_vision_ocr(image_bytes: bytes, label: str = "") -> str:
    """
    Use Gemini Vision to extract text from image bytes.
    Returns "" on any failure so caller can fall back.
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        logger.warning("[OCR/Gemini] GEMINI_API_KEY not set — skipping Vision OCR")
        return ""

    try:
        import google.generativeai as genai  # type: ignore

        genai.configure(api_key=api_key)

        # Determine MIME type for the image bytes
        mime = _guess_image_mime(image_bytes)

        # Try new Client API first (SDK >= 0.8)
        if hasattr(genai, "Client"):
            try:
                from google.generativeai.types import Part  # type: ignore
                client = genai.Client(api_key=api_key)
                model_name = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
                response = client.models.generate_content(
                    model=model_name,
                    contents=[
                        {
                            "role": "user",
                            "parts": [
                                {
                                    "inline_data": {
                                        "mime_type": mime,
                                        "data": base64.b64encode(image_bytes).decode(),
                                    }
                                },
                                {"text": "Extract all text from this image verbatim. Return only the text, no explanations."},
                            ],
                        }
                    ],
                )
                return response.text or ""
            except Exception as e:
                logger.warning("[OCR/Gemini] Client API failed (%s), trying GenerativeModel", e)

        # Fall back to GenerativeModel API
        model_name = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
        model = genai.GenerativeModel(model_name)

        image_part = {
            "mime_type": mime,
            "data": base64.b64encode(image_bytes).decode(),
        }
        response = model.generate_content(
            [
                image_part,
                "Extract all text from this image verbatim. Return only the text, no explanations.",
            ]
        )
        return response.text or ""

    except Exception as exc:
        logger.warning("[OCR/Gemini] Vision OCR failed for %s: %s", label, exc)
        return ""


def _guess_image_mime(image_bytes: bytes) -> str:
    """Detect image MIME type from magic bytes."""
    if image_bytes[:4] == b"\x89PNG":
        return "image/png"
    if image_bytes[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if image_bytes[:4] in (b"RIFF", b"WEBP"):
        return "image/webp"
    if image_bytes[:2] in (b"BM",):
        return "image/bmp"
    if image_bytes[:4] in (b"II*\x00", b"MM\x00*"):
        return "image/tiff"
    return "image/jpeg"  # safe fallback


# ─────────────────────────────────────────────────────────────────────────────
# DOCX
# ─────────────────────────────────────────────────────────────────────────────

def _extract_docx(file_path: str) -> str:
    """Extract text from DOCX using python-docx."""
    from docx import Document  # type: ignore

    doc = Document(file_path)
    parts: list[str] = []

    for para in doc.paragraphs:
        if para.text.strip():
            parts.append(para.text.strip())

    # Also pull text from tables
    for table in doc.tables:
        for row in table.rows:
            row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
            if row_text:
                parts.append(row_text)

    return "\n".join(parts).strip()


# ─────────────────────────────────────────────────────────────────────────────
# PPTX
# ─────────────────────────────────────────────────────────────────────────────

def _extract_pptx(file_path: str) -> str:
    """Extract text from PPTX by iterating slides → shapes → text frames."""
    from pptx import Presentation  # type: ignore
    from pptx.util import Pt  # type: ignore

    prs = Presentation(file_path)
    parts: list[str] = []

    for slide_num, slide in enumerate(prs.slides, start=1):
        slide_texts: list[str] = []
        for shape in slide.shapes:
            if not shape.has_text_frame:
                continue
            for para in shape.text_frame.paragraphs:
                text = "".join(run.text for run in para.runs).strip()
                if text:
                    slide_texts.append(text)
        if slide_texts:
            parts.append(f"[Slide {slide_num}]\n" + "\n".join(slide_texts))

    return "\n\n".join(parts).strip()


# ─────────────────────────────────────────────────────────────────────────────
# XLSX
# ─────────────────────────────────────────────────────────────────────────────

def _extract_xlsx(file_path: str) -> str:
    """Extract text from XLSX by iterating all sheets and cells."""
    import openpyxl  # type: ignore

    wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    parts: list[str] = []

    for sheet in wb.worksheets:
        parts.append(f"[Sheet: {sheet.title}]")
        for row in sheet.iter_rows(values_only=True):
            row_text = "\t".join(str(cell) for cell in row if cell is not None)
            if row_text.strip():
                parts.append(row_text)

    return "\n".join(parts).strip()


# ─────────────────────────────────────────────────────────────────────────────
# CSV
# ─────────────────────────────────────────────────────────────────────────────

def _extract_csv(file_path: str) -> str:
    """Extract text from CSV by joining rows as readable text."""
    parts: list[str] = []
    with open(file_path, "r", encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.reader(f)
        for row in reader:
            row_text = " | ".join(cell.strip() for cell in row if cell.strip())
            if row_text:
                parts.append(row_text)
    return "\n".join(parts).strip()


# ─────────────────────────────────────────────────────────────────────────────
# Chunking (used by flashcard generation and Q&A)
# ─────────────────────────────────────────────────────────────────────────────

def chunk_text(text: str, max_chars: int = 12_000) -> list[str]:
    """
    Split text into chunks of at most max_chars characters,
    splitting on paragraph boundaries where possible.
    """
    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    paragraphs = text.split("\n\n")
    current = ""

    for para in paragraphs:
        if len(current) + len(para) + 2 > max_chars:
            if current:
                chunks.append(current.strip())
            # If a single paragraph is bigger than max_chars, hard-split it
            while len(para) > max_chars:
                chunks.append(para[:max_chars])
                para = para[max_chars:]
            current = para
        else:
            current = current + "\n\n" + para if current else para

    if current.strip():
        chunks.append(current.strip())

    return chunks or [text[:max_chars]]
