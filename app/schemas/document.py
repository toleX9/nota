from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, HttpUrl, ConfigDict


class SignedUrlRequest(BaseModel):
    filename: str = Field(..., description="Original filename from client")
    content_type: str = Field(..., description="MIME type, e.g. application/pdf")
    # Optional hints from client
    size_bytes: Optional[int] = Field(None, ge=0)


class SignedUrlResponse(BaseModel):
    upload_url: str = Field(..., description="Pre-signed PUT URL to upload directly to S3/MinIO")
    file_url: str = Field(..., description="Canonical object URL for later reference")
    key: str = Field(..., description="Object key within the bucket")
    expires_in: int = Field(..., description="Seconds until the pre-signed URL expires")
    required_headers: dict = Field(
        default_factory=lambda: {"Content-Type": "<same-as-request>"},
        description="Headers the client must include when performing the PUT",
    )


class DocumentCreate(BaseModel):
    title: str
    file_url: str
    course: Optional[str] = None
    extracted_text: Optional[str] = None
    pages: Optional[int] = Field(None, ge=1)
    size_bytes: Optional[int] = Field(None, ge=0)
    version: Optional[int] = Field(None, ge=1)


class DocumentOut(BaseModel):
    id: str
    user_id: str
    title: str
    file_url: str
    course: Optional[str] = None
    status: str
    pages: Optional[int] = None
    size_bytes: Optional[int] = None
    version: int
    uploaded_at: datetime
    # True when extracted_text is present and non-empty
    has_text: bool = False
    # Cloudinary media pipeline — None for documents uploaded before Cloudinary
    cloudinary_public_id: Optional[str] = None
    cloudinary_url:       Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

    @classmethod
    def model_validate(cls, obj, **kwargs):  # type: ignore[override]
        instance = super().model_validate(obj, **kwargs)
        raw = getattr(obj, "extracted_text", None)
        if raw and isinstance(raw, str) and len(raw.strip()) >= 50:
            instance.has_text = True
        return instance


# ── Cloudinary-specific response schemas ─────────────────────────────────────

class CloudinaryUploadResponse(BaseModel):
    """Returned by POST /api/upload/image and POST /api/upload/pdf"""
    public_id:  str
    secure_url: str
    width:      Optional[int] = None
    height:     Optional[int] = None


class ExtractImageResponse(BaseModel):
    """Returned by POST /api/extract/image"""
    extracted_text: str
    document_id:    Optional[str] = None