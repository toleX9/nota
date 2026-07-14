from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token, get_password_hash, verify_password
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.token import AuthResponse
from app.schemas.user import (
    UserCreate, UserLogin, UserOut,
    ForgotPasswordRequest, ResetPasswordRequest, GenericMessage,
)
from app.services.email_service import (
    email_service,
    generate_secure_token,
    hash_token,
    password_reset_expiry,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Auth"])


@router.post("/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def signup(payload: UserCreate, db: Session = Depends(get_db)) -> AuthResponse:
    settings   = get_settings()
    email_norm = payload.email.lower().strip()

    existing = db.execute(select(User).where(User.email == email_norm)).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    user = User(
        email=email_norm,
        password_hash=get_password_hash(payload.password),
        name=(payload.name.strip() if payload.name else None),
        university=(payload.university.strip() if payload.university else None),
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    # Log account creation (non-fatal)
    try:
        from app.services.activity_service import log_activity, ACT_ACCOUNT_CREATED
        log_activity(db, user.id, ACT_ACCOUNT_CREATED,
                     f"Account created for {email_norm}", {"email": email_norm})
    except Exception:
        pass

    # Send welcome email — non-fatal, never blocks signup
    try:
        email_service.send_welcome(
            to_email = email_norm,
            name     = user.name or email_norm.split("@")[0],
        )
    except Exception as exc:
        logger.warning("[auth/signup] Welcome email failed for %s: %s", email_norm, exc)

    token = create_access_token(
        subject=user.id,
        additional_claims={"email": user.email, "role": user.role},
    )
    return AuthResponse(
        access_token=token,
        expires_in=settings.JWT_ACCESS_TOKEN_EXPIRES,
        user=UserOut.model_validate(user),
    )


@router.post("/login", response_model=AuthResponse)
def login(payload: UserLogin, db: Session = Depends(get_db)) -> AuthResponse:
    settings   = get_settings()
    email_norm = payload.email.lower().strip()

    user = db.execute(select(User).where(User.email == email_norm)).scalar_one_or_none()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Invalid email or password")

    token = create_access_token(
        subject=user.id,
        additional_claims={"email": user.email, "role": user.role},
    )
    return AuthResponse(
        access_token=token,
        expires_in=settings.JWT_ACCESS_TOKEN_EXPIRES,
        user=UserOut.model_validate(user),
    )


@router.get("/me", response_model=UserOut)
def get_me(
    current_user: User = Depends(get_current_user),
    db: Session        = Depends(get_db),
) -> UserOut:
    """
    Return the current authenticated user's full profile.
    Always refreshes from DB. Falls back gracefully if refresh fails.
    """
    try:
        db.refresh(current_user)
    except Exception as exc:
        logger.warning("db.refresh failed for user %s: %s", current_user.id, exc)
        # Non-fatal — return whatever we have; don't crash the 500

    # Use getattr with safe defaults so missing columns never cause a 500
    def _iso(v):
        if v is None:
            return None
        if hasattr(v, "isoformat"):
            return v.isoformat()
        return str(v)

    return UserOut(
        id                  = str(current_user.id),
        email               = current_user.email,
        name                = getattr(current_user, "name", None),
        university          = getattr(current_user, "university", None),
        role                = getattr(current_user, "role", "student"),
        plan                = getattr(current_user, "plan", "free"),
        subscription_status = getattr(current_user, "subscription_status", None),
        current_period_end  = _iso(getattr(current_user, "current_period_end", None)),
        last_payment_date   = _iso(getattr(current_user, "last_payment_date", None)),
        upgraded_at         = _iso(getattr(current_user, "upgraded_at", None)),
        avatar_public_id    = getattr(current_user, "avatar_public_id", None),
        avatar_url          = getattr(current_user, "avatar_url", None),
    )


# ══════════════════════════════════════════════════════════════════════════════
# PASSWORD RESET
# ══════════════════════════════════════════════════════════════════════════════

@router.post("/forgot-password", response_model=GenericMessage)
def forgot_password(
    payload: ForgotPasswordRequest,
    db: Session = Depends(get_db),
) -> GenericMessage:
    """
    Request a password-reset link.

    Always returns the same generic message regardless of whether the
    email exists — prevents user enumeration.

    Flow:
    1. Look up user by email.
    2. Generate a secure random token; store only its SHA-256 hash in DB.
    3. Set 30-minute expiry.
    4. Send reset link via Brevo (non-fatal if email fails).
    """
    _GENERIC = GenericMessage(
        message="If that email is registered you'll receive a reset link shortly."
    )

    email_norm = payload.email.lower().strip()

    user = db.execute(
        select(User).where(User.email == email_norm)
    ).scalar_one_or_none()

    if not user:
        # Don't reveal whether the email exists
        logger.info("[auth/forgot-password] No account found for %s (not disclosed)", email_norm)
        return _GENERIC

    # Generate token pair
    raw_token    = generate_secure_token()
    token_hash   = hash_token(raw_token)
    expiry       = password_reset_expiry(minutes=30)

    # Persist hash + expiry (never the raw token)
    user.reset_token_hash   = token_hash
    user.reset_token_expiry = expiry
    db.commit()

    # Send email — non-fatal
    try:
        sent = email_service.send_password_reset(
            to_email    = email_norm,
            name        = user.name or email_norm.split("@")[0],
            reset_token = raw_token,
            expires_at  = expiry,
        )
        if not sent:
            logger.warning("[auth/forgot-password] Email not delivered for %s", email_norm)
    except Exception as exc:
        logger.error("[auth/forgot-password] Email exception for %s: %s", email_norm, exc)

    return _GENERIC


@router.post("/reset-password", response_model=GenericMessage)
def reset_password(
    payload: ResetPasswordRequest,
    db: Session = Depends(get_db),
) -> GenericMessage:
    """
    Consume a password-reset token and update the password.

    Security:
    - Token is single-use (cleared on success).
    - Expires after 30 minutes.
    - Raw token never stored; only SHA-256 hash compared.
    - Generic error messages to prevent user enumeration.
    """
    _INVALID = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Invalid or expired reset link. Please request a new one.",
    )

    email_norm = payload.email.lower().strip()

    user = db.execute(
        select(User).where(User.email == email_norm)
    ).scalar_one_or_none()

    if not user or not user.reset_token_hash or not user.reset_token_expiry:
        logger.warning("[auth/reset-password] No valid reset state for %s", email_norm)
        raise _INVALID

    # Check expiry
    now = datetime.now(timezone.utc)
    expiry = user.reset_token_expiry
    # Ensure timezone-aware comparison
    if expiry.tzinfo is None:
        from datetime import timezone as _tz
        expiry = expiry.replace(tzinfo=_tz.utc)

    if now > expiry:
        logger.info("[auth/reset-password] Expired token for %s", email_norm)
        # Clear expired token
        user.reset_token_hash   = None
        user.reset_token_expiry = None
        db.commit()
        raise _INVALID

    # Compare hashes (timing-safe via == on hex strings is fine for SHA-256)
    submitted_hash = hash_token(payload.token)
    if submitted_hash != user.reset_token_hash:
        logger.warning("[auth/reset-password] Token mismatch for %s", email_norm)
        raise _INVALID

    # Update password and invalidate token (single-use)
    user.password_hash      = get_password_hash(payload.new_password)
    user.reset_token_hash   = None
    user.reset_token_expiry = None
    db.commit()

    logger.info("[auth/reset-password] Password updated for %s", email_norm)
    return GenericMessage(message="Password updated successfully. You can now log in.")
