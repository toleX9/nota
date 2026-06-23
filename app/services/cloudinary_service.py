"""
app/services/cloudinary_service.py

Cloudinary media pipeline helper.

Rules enforced here:
- Always store both public_id AND secure_url — never reconstruct URLs
- Server-side only — credentials never reach the client
- Cloudinary stores media only; all business data stays in the DB
- Never load full-size in list views — apply transformations at URL level

Usage:
    from app.services.cloudinary_service import (
        upload_image, upload_raw, delete_asset,
        thumb_url, avatar_url, cloudinary_available,
    )
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class CloudinaryAsset:
    """Returned by every successful upload."""
    public_id:  str
    secure_url: str
    width:      Optional[int] = None
    height:     Optional[int] = None
    resource_type: str = "image"
    format:     Optional[str] = None
    bytes:      Optional[int] = None


def _configure():
    """Configure the Cloudinary SDK from environment vars (idempotent)."""
    import cloudinary  # type: ignore
    cloud_name = os.getenv("CLOUDINARY_CLOUD_NAME", "")
    api_key    = os.getenv("CLOUDINARY_API_KEY", "")
    api_secret = os.getenv("CLOUDINARY_API_SECRET", "")
    cloudinary.config(
        cloud_name=cloud_name,
        api_key=api_key,
        api_secret=api_secret,
        secure=True,
    )
    return bool(cloud_name and api_key and api_secret)


def cloudinary_available() -> bool:
    """Return True only if all three credentials are present."""
    return bool(
        os.getenv("CLOUDINARY_CLOUD_NAME")
        and os.getenv("CLOUDINARY_API_KEY")
        and os.getenv("CLOUDINARY_API_SECRET")
    )


# ─────────────────────────────────────────────────────────────────────────────
# Upload helpers
# ─────────────────────────────────────────────────────────────────────────────

def upload_image(
    source: str | bytes,
    folder: str = "study-notes/images",
    public_id: str | None = None,
    overwrite: bool = False,
) -> CloudinaryAsset:
    """
    Upload an image (file path or raw bytes) to Cloudinary.

    Args:
        source:    Absolute file path OR raw bytes of the image
        folder:    Cloudinary folder (e.g. "study-notes/images", "avatars")
        public_id: Optional explicit public_id (omit to let Cloudinary generate one)
        overwrite: If True, replace an existing asset with the same public_id

    Returns:
        CloudinaryAsset with public_id, secure_url, width, height
    """
    if not _configure():
        raise RuntimeError(
            "Cloudinary is not configured. "
            "Set CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY, CLOUDINARY_API_SECRET."
        )

    import cloudinary.uploader  # type: ignore

    upload_opts: dict = {
        "folder":       folder,
        "overwrite":    overwrite,
        "resource_type": "image",
        "use_filename": False,
    }
    if public_id:
        upload_opts["public_id"] = public_id

    # Accept bytes → write to a temp BytesIO for the SDK
    if isinstance(source, bytes):
        import io
        source = io.BytesIO(source)  # type: ignore[assignment]

    result = cloudinary.uploader.upload(source, **upload_opts)
    logger.info(
        "[cloudinary] uploaded image: public_id=%s  url=%s",
        result.get("public_id"), result.get("secure_url")
    )
    return CloudinaryAsset(
        public_id=result["public_id"],
        secure_url=result["secure_url"],
        width=result.get("width"),
        height=result.get("height"),
        resource_type="image",
        format=result.get("format"),
        bytes=result.get("bytes"),
    )


def upload_raw(
    source: str | bytes,
    folder: str = "study-notes/pdfs",
    public_id: str | None = None,
    original_filename: str | None = None,
) -> CloudinaryAsset:
    """
    Upload a raw/binary file (PDF, DOCX, etc.) to Cloudinary.
    resource_type="raw" — Cloudinary stores it verbatim, no image processing.

    Returns:
        CloudinaryAsset — note width/height will be None for raw files
    """
    if not _configure():
        raise RuntimeError(
            "Cloudinary is not configured. "
            "Set CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY, CLOUDINARY_API_SECRET."
        )

    import cloudinary.uploader  # type: ignore

    upload_opts: dict = {
        "folder":         folder,
        "resource_type":  "raw",
        "use_filename":   False,
    }
    if public_id:
        upload_opts["public_id"] = public_id

    if isinstance(source, bytes):
        import io
        source = io.BytesIO(source)  # type: ignore[assignment]

    result = cloudinary.uploader.upload(source, **upload_opts)
    logger.info(
        "[cloudinary] uploaded raw: public_id=%s  url=%s",
        result.get("public_id"), result.get("secure_url")
    )
    return CloudinaryAsset(
        public_id=result["public_id"],
        secure_url=result["secure_url"],
        resource_type="raw",
        format=result.get("format"),
        bytes=result.get("bytes"),
    )


def delete_asset(public_id: str, resource_type: str = "image") -> bool:
    """
    Delete an asset from Cloudinary by public_id.
    Returns True on success, False on any error (non-fatal).
    """
    if not _configure():
        logger.warning("[cloudinary] delete_asset: credentials not configured")
        return False

    try:
        import cloudinary.uploader  # type: ignore
        result = cloudinary.uploader.destroy(public_id, resource_type=resource_type)
        ok = result.get("result") == "ok"
        logger.info("[cloudinary] delete %s (resource_type=%s): %s", public_id, resource_type, result.get("result"))
        return ok
    except Exception as exc:
        logger.warning("[cloudinary] delete_asset failed for %s: %s", public_id, exc)
        return False


# ─────────────────────────────────────────────────────────────────────────────
# URL transformation helpers — ALWAYS transform at URL level, never upload copies
# ─────────────────────────────────────────────────────────────────────────────

def thumb_url(secure_url: str, width: int = 400, height: int = 280) -> str:
    """
    Derive a thumbnail URL from a stored secure_url by injecting a
    w_{width},h_{height},c_fill,f_auto,q_auto transformation.

    This mutates the URL string — no new upload is needed.
    Falls back to the original URL if transformation fails.
    """
    try:
        # Insert transformation segment right after /upload/
        # Input:  https://res.cloudinary.com/{cloud}/image/upload/{version}/{public_id}.ext
        # Output: https://res.cloudinary.com/{cloud}/image/upload/w_400,h_280,c_fill,f_auto,q_auto/{version}/{public_id}.ext
        transform = f"w_{width},h_{height},c_fill,f_auto,q_auto"
        return _inject_transform(secure_url, transform)
    except Exception as exc:
        logger.warning("[cloudinary] thumb_url failed for %s: %s", secure_url, exc)
        return secure_url


def avatar_url(secure_url: str, size: int = 120) -> str:
    """
    Derive an avatar URL: w_{size},h_{size},c_fill,g_face,r_max,f_auto,q_auto.
    """
    try:
        transform = f"w_{size},h_{size},c_fill,g_face,r_max,f_auto,q_auto"
        return _inject_transform(secure_url, transform)
    except Exception as exc:
        logger.warning("[cloudinary] avatar_url failed for %s: %s", secure_url, exc)
        return secure_url


def pdf_page_image_url(secure_url: str, page: int = 1) -> str:
    """
    Generate a URL for a specific page of a PDF stored on Cloudinary.
    Cloudinary converts the requested page to a JPEG on-the-fly.

    NOTE: The PDF must be uploaded as resource_type="image" (not "raw") for
    this to work — Cloudinary processes multi-page PDFs as image sequences.

    Args:
        secure_url: The secure_url stored on the Document record
        page:       1-indexed page number
    Returns:
        URL to a JPEG rendering of that page
    """
    try:
        transform = f"pg_{page},f_jpg,q_auto"
        return _inject_transform(secure_url, transform)
    except Exception as exc:
        logger.warning("[cloudinary] pdf_page_image_url failed: %s", exc)
        return secure_url


def _inject_transform(url: str, transform: str) -> str:
    """
    Inject a transformation string immediately after /upload/ in a Cloudinary URL.
    Works for both versioned (v123456/...) and non-versioned paths.
    """
    marker = "/upload/"
    idx = url.find(marker)
    if idx == -1:
        # Not a Cloudinary URL — return unchanged
        return url
    insert_at = idx + len(marker)
    return url[:insert_at] + transform + "/" + url[insert_at:]
