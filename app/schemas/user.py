from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, EmailStr, ConfigDict, Field, model_validator

class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=8, description="Password must be at least 8 characters long")
    name: Optional[str] = None
    university: Optional[str] = None


class UserLogin(BaseModel):
    email: EmailStr
    password: str
    remember_me: bool = False


class UserOut(BaseModel):
    id: str
    email: EmailStr
    name: Optional[str] = None
    university: Optional[str] = None
    role: str
    plan: str = "free"
    # Billing / subscription — stored as ISO strings for JSON serialization
    subscription_status: Optional[str] = None
    current_period_end:  Optional[str] = None
    last_payment_date:   Optional[str] = None
    upgraded_at:         Optional[str] = None
    # Cloudinary avatar
    avatar_public_id: Optional[str] = None
    avatar_url:       Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def _serialize_datetimes(cls, values):
        """Convert datetime fields to ISO strings before validation."""
        # Works for both ORM objects (getattr) and dicts
        def _iso(v) -> Optional[str]:
            if v is None:
                return None
            if isinstance(v, datetime):
                return v.isoformat()
            return str(v) if v else None

        if hasattr(values, "__dict__"):
            # ORM object — convert in-place via a proxy dict
            raw = {
                "id":                  getattr(values, "id", None),
                "email":               getattr(values, "email", None),
                "name":                getattr(values, "name", None),
                "university":          getattr(values, "university", None),
                "role":                getattr(values, "role", "student"),
                "plan":                getattr(values, "plan", "free"),
                "subscription_status": getattr(values, "subscription_status", None),
                "current_period_end":  _iso(getattr(values, "current_period_end", None)),
                "last_payment_date":   _iso(getattr(values, "last_payment_date", None)),
                "upgraded_at":         _iso(getattr(values, "upgraded_at", None)),
                "avatar_public_id":    getattr(values, "avatar_public_id", None),
                "avatar_url":          getattr(values, "avatar_url", None),
            }
            return raw

        # Plain dict — convert datetime values
        if isinstance(values, dict):
            for field in ("current_period_end", "last_payment_date", "upgraded_at"):
                if field in values:
                    values[field] = _iso(values[field])
        return values


# ── Password reset schemas ─────────────────────────────────────────────────────

class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    email: EmailStr
    token: str
    new_password: str = Field(..., min_length=8, description="New password (min 8 chars)")


class GenericMessage(BaseModel):
    message: str
