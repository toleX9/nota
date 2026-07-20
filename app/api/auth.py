"""
app/api/auth.py

Authentication router — all /auth/* endpoints.

Endpoints
---------
  POST /auth/signup                — create account + send verification email
  POST /auth/login                 — login (supports remember_me)
  GET  /auth/me                    — current user
  GET  /auth/verify-email          — consume email verification token
  POST /auth/resend-verification   — resend verification email
  POST /auth/forgot-password       — request password reset link
  POST /auth/reset-password        — consume reset token, update password
  POST /auth/google                — Google OAuth (id_token exchange)

Security rules
--------------
* Raw tokens never stored — only SHA-256 hashes.
* forgot-password / resend-verification always return 200 (no user enumeration).
* Email failures never block signup or login.
* Google users skip email verification (Google already verified the address).
"""
from __future__ import annotations

import hashlib
import logging
import secrets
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
    send_verification_email,
    send_reset_email,
    send_welcome_email,
    send_password_changed_email,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["Auth"])

_GENERIC_RESET   = "If that email is registered you'll receive a reset link shortly."
_GENERIC_VERIFY  = "If that email exists and is unverified, a new link will be sent."


# ══════════════════════════════════════════════════════════════════════════════
# SIGNUP
# ══════════════════════════════════════════════════════════════════════════════

@router.post("/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def signup(payload: UserCreate, db: Session = Depends(get_db)) -> AuthResponse:
    settings   = get_settings()
    email_norm = payload.email.lower().strip()

    existing = db.execute(select(User).where(User.email == email_norm)).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="Email already registered")

    # Create user
    user = User(
        email         = email_norm,
        password_hash = get_password_hash(payload.password),
        name          = payload.name.strip() if payload.name else None,
        university    = payload.university.strip() if payload.university else None,
        email_verified = False,
    )

    # Generate verification token (hash stored, raw sent in email)
    raw_vtoken       = secrets.token_urlsafe(32)
    user.verification_token_hash = hashlib.sha256(raw_vtoken.encode()).hexdigest()

    db.add(user)
    db.commit()
    db.refresh(user)

    # Activity log (non-fatal)
    try:
        from app.services.activity_service import log_activity, ACT_ACCOUNT_CREATED
        log_activity(db, user.id, ACT_ACCOUNT_CREATED,
                     f"Account created for {email_norm}", {"email": email_norm})
    except Exception:
        pass

    # Send verification email (non-fatal)
    try:
        verify_url = (
            f"{settings.FRONTEND_URL}/verify-email"
            f"?token={raw_vtoken}&email={email_norm}"
        )
        sent = send_verification_email(
            to_email   = email_norm,
            name       = user.name or email_norm.split("@")[0],
            verify_url = verify_url,
        )
        logger.info("[auth/signup] Verification email sent=%s to %s", sent, email_norm)
    except Exception as exc:
        logger.warning("[auth/signup] Verification email failed for %s: %s", email_norm, exc)

    token = create_access_token(
        subject           = user.id,
        additional_claims = {"email": user.email, "role": user.role},
    )
    return AuthResponse(
        access_token = token,
        expires_in   = settings.JWT_ACCESS_TOKEN_EXPIRES,
        user         = UserOut.model_validate(user),
    )


# ══════════════════════════════════════════════════════════════════════════════
# LOGIN
# ══════════════════════════════════════════════════════════════════════════════

@router.post("/login", response_model=AuthResponse)
def login(payload: UserLogin, db: Session = Depends(get_db)) -> AuthResponse:
    settings   = get_settings()
    email_norm = payload.email.lower().strip()

    user = db.execute(select(User).where(User.email == email_norm)).scalar_one_or_none()

    # Skip password check for Google OAuth accounts (empty password_hash)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Invalid email or password")

    if user.password_hash and not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Invalid email or password")

    # remember_me — 30 days vs 1 hour
    remember = getattr(payload, "remember_me", False)
    expires  = 60 * 60 * 24 * 30 if remember else settings.JWT_ACCESS_TOKEN_EXPIRES

    token = create_access_token(
        subject           = user.id,
        additional_claims = {"email": user.email, "role": user.role},
        expires_seconds   = expires,
    )
    return AuthResponse(
        access_token = token,
        expires_in   = expires,
        user         = UserOut.model_validate(user),
    )


# ══════════════════════════════════════════════════════════════════════════════
# ME
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/me", response_model=UserOut)
def get_me(
    current_user: User = Depends(get_current_user),
    db: Session        = Depends(get_db),
) -> UserOut:
    try:
        db.refresh(current_user)
    except Exception as exc:
        logger.warning("db.refresh failed for user %s: %s", current_user.id, exc)

    def _iso(v):
        if v is None: return None
        return v.isoformat() if hasattr(v, "isoformat") else str(v)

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
# EMAIL VERIFICATION
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/verify-email")
def verify_email(token: str, db: Session = Depends(get_db)):
    """Consume a verification token from the email link."""
    token_hash = hashlib.sha256(token.encode()).hexdigest()

    user = db.execute(
        select(User).where(User.verification_token_hash == token_hash)
    ).scalar_one_or_none()

    if not user:
        raise HTTPException(status_code=400,
                            detail="Invalid or expired verification link")

    if getattr(user, "email_verified", False):
        return {"message": "Email already verified", "already_verified": True}

    user.email_verified          = True
    user.verification_token_hash = None
    db.commit()

    logger.info("[auth/verify-email] Verified %s", user.email)

    # Send welcome email now that address is confirmed (non-fatal)
    try:
        send_welcome_email(user.email, user.name or "")
    except Exception:
        pass

    return {"message": "Email verified successfully", "email": user.email}


@router.post("/resend-verification", response_model=GenericMessage)
def resend_verification(payload: dict, db: Session = Depends(get_db)) -> GenericMessage:
    """Resend verification email. Always returns 200 to prevent enumeration."""
    settings   = get_settings()
    email_norm = (payload.get("email") or "").lower().strip()

    user = db.execute(
        select(User).where(User.email == email_norm)
    ).scalar_one_or_none()

    if user and not getattr(user, "email_verified", True):
        raw_token = secrets.token_urlsafe(32)
        user.verification_token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        db.commit()

        verify_url = (
            f"{settings.FRONTEND_URL}/verify-email"
            f"?token={raw_token}&email={email_norm}"
        )
        try:
            send_verification_email(email_norm, user.name or "", verify_url)
        except Exception as exc:
            logger.error("[auth/resend-verification] email failed: %s", exc)

    return GenericMessage(message=_GENERIC_VERIFY)


# ══════════════════════════════════════════════════════════════════════════════
# FORGOT PASSWORD
# ══════════════════════════════════════════════════════════════════════════════

@router.post("/forgot-password", response_model=GenericMessage)
def forgot_password(
    payload: ForgotPasswordRequest,
    db: Session = Depends(get_db),
) -> GenericMessage:
    """Request a password-reset link. Always returns 200 (no enumeration)."""
    email_norm = payload.email.lower().strip()

    user = db.execute(
        select(User).where(User.email == email_norm)
    ).scalar_one_or_none()

    if not user:
        logger.info("[auth/forgot-password] No account: %s", email_norm)
        return GenericMessage(message=_GENERIC_RESET)

    settings      = get_settings()
    raw_token     = generate_secure_token()
    token_hash    = hash_token(raw_token)
    expiry        = password_reset_expiry(minutes=30)

    user.reset_token_hash   = token_hash
    user.reset_token_expiry = expiry
    db.commit()

    reset_url   = f"{settings.FRONTEND_URL}/reset-password?token={raw_token}&email={email_norm}"
    expires_str = expiry.strftime("%d %b %Y at %H:%M")

    try:
        sent = send_reset_email(email_norm, reset_url, expires_str)
        logger.info("[auth/forgot-password] email sent=%s to %s", sent, email_norm)
    except Exception as exc:
        logger.error("[auth/forgot-password] email exception for %s: %s", email_norm, exc)

    return GenericMessage(message=_GENERIC_RESET)


# ══════════════════════════════════════════════════════════════════════════════
# RESET PASSWORD
# ══════════════════════════════════════════════════════════════════════════════

@router.post("/reset-password", response_model=GenericMessage)
def reset_password(
    payload: ResetPasswordRequest,
    db: Session = Depends(get_db),
) -> GenericMessage:
    """Consume reset token, update password, invalidate token (single use)."""
    _INVALID = HTTPException(
        status_code=400,
        detail="Invalid or expired reset link. Please request a new one.",
    )
    email_norm = payload.email.lower().strip()

    user = db.execute(
        select(User).where(User.email == email_norm)
    ).scalar_one_or_none()

    if not user or not user.reset_token_hash or not user.reset_token_expiry:
        logger.warning("[auth/reset-password] No valid reset state for %s", email_norm)
        raise _INVALID

    # Expiry check
    now    = datetime.now(timezone.utc)
    expiry = user.reset_token_expiry
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if now > expiry:
        logger.info("[auth/reset-password] Expired token for %s", email_norm)
        user.reset_token_hash = None; user.reset_token_expiry = None
        db.commit()
        raise _INVALID

    # Token comparison
    if hash_token(payload.token) != user.reset_token_hash:
        logger.warning("[auth/reset-password] Token mismatch for %s", email_norm)
        raise _INVALID

    # Update password — invalidate token
    user.password_hash      = get_password_hash(payload.new_password)
    user.reset_token_hash   = None
    user.reset_token_expiry = None
    db.commit()

    logger.info("[auth/reset-password] Password updated for %s", email_norm)

    # Security notification (non-fatal)
    try:
        send_password_changed_email(email_norm, user.name or "")
    except Exception:
        pass

    return GenericMessage(message="Password updated successfully. You can now log in.")


# ══════════════════════════════════════════════════════════════════════════════
# GOOGLE OAUTH
# ══════════════════════════════════════════════════════════════════════════════

@router.post("/google", response_model=AuthResponse)
def google_auth(payload: dict, db: Session = Depends(get_db)) -> AuthResponse:
    """
    Exchange a Google token for a NotaAI JWT.

    Accepts either:
      - access_token  (from useGoogleLogin implicit flow — fetches userinfo)
      - credential    (id_token from GoogleLogin component — verifies directly)

    Creates the user on first login. Google users skip email verification.
    """
    import requests as _requests

    settings     = get_settings()
    access_token = payload.get("access_token", "")
    credential   = payload.get("credential", "")

    email  = ""
    name   = ""
    avatar = ""

    if access_token:
        # ── Implicit flow: exchange access_token for user info via Google API ──
        try:
            resp = _requests.get(
                "https://www.googleapis.com/oauth2/v2/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=10,
            )
            if not resp.ok:
                logger.warning("[auth/google] userinfo failed: %s %s", resp.status_code, resp.text[:120])
                raise HTTPException(status_code=401, detail="Could not fetch Google user info")
            info   = resp.json()
            email  = (info.get("email") or "").lower().strip()
            name   = info.get("name") or info.get("given_name") or ""
            avatar = info.get("picture") or ""
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("[auth/google] userinfo exception: %s", exc)
            raise HTTPException(status_code=401, detail=f"Google auth failed: {exc}")

    elif credential:
        # ── id_token flow: verify directly with google-auth library ──
        if not settings.GOOGLE_CLIENT_ID:
            raise HTTPException(status_code=501, detail="Google OAuth not configured")
        try:
            from google.oauth2 import id_token as google_id_token  # type: ignore
            from google.auth.transport import requests as google_requests  # type: ignore
            id_info = google_id_token.verify_oauth2_token(
                credential,
                google_requests.Request(),
                settings.GOOGLE_CLIENT_ID,
            )
            email  = (id_info.get("email") or "").lower().strip()
            name   = id_info.get("name", "")
            avatar = id_info.get("picture", "")
        except Exception as exc:
            logger.warning("[auth/google] Token verification failed: %s", exc)
            raise HTTPException(status_code=401, detail=f"Invalid Google token: {exc}")
    else:
        raise HTTPException(status_code=400, detail="No Google token provided")

    if not email:
        raise HTTPException(status_code=400, detail="No email in Google token")

    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()

    if not user:
        user = User(
            email          = email,
            name           = name,
            password_hash  = "",
            email_verified = True,
            plan           = "free",
            avatar_url     = avatar or None,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        logger.info("[auth/google] New user created: %s", email)
        try:
            send_welcome_email(email, name)
        except Exception:
            pass
    else:
        changed = False
        if not user.name and name:
            user.name = name; changed = True
        if not user.avatar_url and avatar:
            user.avatar_url = avatar; changed = True
        if not getattr(user, "email_verified", False):
            user.email_verified = True; changed = True
        if changed:
            db.commit()

    expires = settings.JWT_ACCESS_TOKEN_EXPIRES
    token   = create_access_token(
        subject           = user.id,
        additional_claims = {"email": user.email, "role": user.role},
        expires_seconds   = expires,
    )
    return AuthResponse(
        access_token = token,
        expires_in   = expires,
        user         = UserOut.model_validate(user),
    )
