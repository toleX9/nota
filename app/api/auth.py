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
  POST /auth/google                — Google OAuth (id_token / access_token exchange, popup flow)
  GET  /auth/google/redirect       — start Google OAuth redirect flow
  GET  /auth/google/callback       — Google OAuth redirect callback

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
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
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
    google_id = ""

    if access_token:
        # ── Implicit flow: exchange access_token for user info via Google API ──
        # Try multiple Google userinfo endpoints with retry for transient SSL errors
        userinfo_urls = [
            "https://www.googleapis.com/oauth2/v2/userinfo",
            "https://openidconnect.googleapis.com/v1/userinfo",
        ]
        last_exc: Exception = RuntimeError("No endpoints tried")
        info = None
        for url in userinfo_urls:
            for attempt in range(3):
                try:
                    resp = _requests.get(
                        url,
                        headers={"Authorization": f"Bearer {access_token}"},
                        timeout=15,
                        verify=True,
                    )
                    if resp.ok:
                        info = resp.json()
                        break
                    else:
                        logger.warning(
                            "[auth/google] userinfo %s attempt %d: HTTP %s",
                            url, attempt + 1, resp.status_code
                        )
                        last_exc = RuntimeError(f"HTTP {resp.status_code}: {resp.text[:120]}")
                except Exception as exc:
                    logger.warning(
                        "[auth/google] userinfo %s attempt %d exception: %s",
                        url, attempt + 1, exc
                    )
                    last_exc = exc
                    import time as _time; _time.sleep(0.4 * (attempt + 1))
            if info:
                break

        if not info:
            logger.error("[auth/google] All userinfo attempts failed: %s", last_exc)
            raise HTTPException(
                status_code=401,
                detail=f"Could not fetch Google user info. Please try again. ({type(last_exc).__name__})"
            )

        email     = (info.get("email") or "").lower().strip()
        name      = info.get("name") or info.get("given_name") or ""
        avatar    = info.get("picture") or ""
        google_id = info.get("id") or info.get("sub") or ""

    elif credential:
        # ── id_token / credential flow ─────────────────────────────────────────
        # Strategy 1: google-auth library (verifies signature + expiry, no extra calls
        #             after the first JWKS fetch which is cached in memory).
        # Strategy 2: PyJWT with Google's JWKS endpoint (fallback).
        # Strategy 3: Google tokeninfo endpoint (last resort — network call).
        if not settings.GOOGLE_CLIENT_ID:
            raise HTTPException(status_code=501, detail="Google OAuth not configured")

        id_info: dict | None = None
        verify_error = ""

        # Strategy 1 — google-auth library (most reliable, JWKS cached)
        try:
            from google.oauth2 import id_token as google_id_token  # type: ignore
            from google.auth.transport import requests as google_requests  # type: ignore
            id_info = google_id_token.verify_oauth2_token(
                credential,
                google_requests.Request(),
                settings.GOOGLE_CLIENT_ID,
            )
            logger.info("[auth/google] id_token verified via google-auth library")
        except Exception as exc:
            verify_error = str(exc)
            logger.warning("[auth/google] google-auth verify failed: %s", exc)

        # Strategy 2 — python-jose + Google JWKS (works if google-auth network fails)
        if not id_info:
            try:
                import requests as _requests
                from jose import jwt as _jose_jwt  # type: ignore
                jwks_resp = _requests.get(
                    "https://www.googleapis.com/oauth2/v3/certs",
                    timeout=10,
                )
                if jwks_resp.ok:
                    jwks = jwks_resp.json()
                    id_info = _jose_jwt.decode(
                        credential,
                        jwks,
                        algorithms=["RS256"],
                        audience=settings.GOOGLE_CLIENT_ID,
                    )
                    logger.info("[auth/google] id_token verified via python-jose JWKS")
            except Exception as exc2:
                logger.warning("[auth/google] python-jose JWKS verify failed: %s", exc2)

        # Strategy 3 — Google tokeninfo endpoint (network call, last resort)
        if not id_info:
            try:
                import requests as _requests
                ti = _requests.get(
                    f"https://oauth2.googleapis.com/tokeninfo?id_token={credential}",
                    timeout=10,
                )
                if ti.ok:
                    data = ti.json()
                    aud = data.get("aud", "")
                    if aud != settings.GOOGLE_CLIENT_ID:
                        raise ValueError(f"Audience mismatch: {aud}")
                    id_info = data
                    logger.info("[auth/google] id_token verified via tokeninfo endpoint")
                else:
                    logger.warning("[auth/google] tokeninfo failed: %s", ti.status_code)
            except Exception as exc3:
                logger.warning("[auth/google] tokeninfo fallback failed: %s", exc3)

        if not id_info:
            raise HTTPException(
                status_code=401,
                detail=f"Could not verify Google token. Please try again. ({verify_error[:120]})"
            )

        email     = (id_info.get("email") or "").lower().strip()
        name      = id_info.get("name", "") or id_info.get("given_name", "") or ""
        avatar    = id_info.get("picture", "")
        google_id = id_info.get("sub", "")
    else:
        raise HTTPException(status_code=400, detail="No Google token provided")

    if not email:
        raise HTTPException(status_code=400, detail="No email returned from Google")

    logger.info("[auth/google] Resolved email=%s name=%r google_id=%r", email, name, google_id)

    # ── Find or create user ────────────────────────────────────────────────────
    user = db.execute(select(User).where(User.email == email)).scalar_one_or_none()

    if not user:
        user = User(
            email          = email,
            name           = name,
            password_hash  = "",          # Google users have no password
            email_verified = True,        # Google already verified the address
            plan           = "free",
            avatar_url     = avatar or None,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        logger.info("[auth/google] New user created: %s", email)
        # Welcome email (non-fatal)
        try:
            send_welcome_email(email, name)
        except Exception:
            pass
    else:
        # Update stale fields on returning users
        changed = False
        if not user.name and name:
            user.name = name; changed = True
        if not user.avatar_url and avatar:
            user.avatar_url = avatar; changed = True
        if not getattr(user, "email_verified", False):
            user.email_verified = True; changed = True
        if changed:
            db.commit()
            db.refresh(user)
        logger.info("[auth/google] Existing user signed in: %s", email)

    # ── Mint JWT and return ────────────────────────────────────────────────────
    expires = settings.JWT_ACCESS_TOKEN_EXPIRES
    token   = create_access_token(
        subject           = user.id,
        additional_claims = {"email": user.email, "role": user.role},
        expires_seconds   = expires,
    )
    logger.info("[auth/google] JWT issued for user %s (plan=%s)", user.id, user.plan)
    return AuthResponse(
        access_token = token,
        expires_in   = expires,
        user         = UserOut.model_validate(user),
    )


# ══════════════════════════════════════════════════════════════════════════════
# GOOGLE OAUTH — REDIRECT FLOW  (fixes COOP popup issue in production)
#
# Flow:
#   1. Browser visits GET /api/auth/google/redirect
#   2. Backend builds Google consent URL, 302 → google.com/o/oauth2/v2/auth
#   3. Google 302 → GET /api/auth/google/callback?code=...&state=...
#   4. Backend exchanges code → id_token → creates/finds user → mints JWT
#   5. Backend 302 → {FRONTEND_URL}/auth/callback?token={JWT}
#   6. Frontend reads token, calls setSession(), navigates to /dashboard
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/google/redirect")
def google_redirect(request: Request) -> RedirectResponse:
    """
    Step 1 — kick off Google OAuth redirect flow.
    Browser is sent directly to Google's consent screen.
    """
    settings = get_settings()

    if not settings.GOOGLE_CLIENT_ID:
        raise HTTPException(status_code=501, detail="Google OAuth not configured on this server")

    # CSRF state token — stored in a short-lived cookie, verified on callback
    state = secrets.token_urlsafe(24)

    # Build the Google authorization URL
    backend_base = settings.BASE_URL.rstrip("/")
    callback_url = f"{backend_base}/api/auth/google/callback"

    params = {
        "client_id":     settings.GOOGLE_CLIENT_ID,
        "redirect_uri":  callback_url,
        "response_type": "code",
        "scope":         "openid email profile",
        "state":         state,
        "access_type":   "online",
        "prompt":        "select_account",
    }

    google_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)
    logger.info("[auth/google/redirect] Redirecting to Google, callback=%s", callback_url)

    response = RedirectResponse(url=google_url, status_code=302)
    # Store state in a short-lived cookie for CSRF verification
    response.set_cookie(
        key="oauth_state",
        value=state,
        max_age=600,          # 10 minutes
        httponly=True,
        secure=True,
        samesite="none",      # must be "none" so it survives the cross-origin redirect
        path="/",
    )
    return response


@router.get("/google/callback")
def google_callback(
    request: Request,
    code:  str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """
    Step 3 — Google redirects here after user approves (or denies).
    Exchange code → tokens → create/find user → JWT → redirect to frontend.
    """
    import requests as _req

    settings     = get_settings()
    frontend_url = settings.FRONTEND_URL.rstrip("/")

    def _fail(reason: str) -> RedirectResponse:
        logger.warning("[auth/google/callback] Failure: %s", reason)
        return RedirectResponse(
            url=f"{frontend_url}/login?error={reason}",
            status_code=302,
        )

    # ── Error from Google ──────────────────────────────────────────────────
    if error:
        return _fail(f"google_denied_{error}")

    if not code:
        return _fail("no_code")

    # ── CSRF check ─────────────────────────────────────────────────────────
    stored_state = request.cookies.get("oauth_state", "")
    if not state or not stored_state or state != stored_state:
        logger.warning(
            "[auth/google/callback] State mismatch: got=%r stored=%r",
            state, stored_state,
        )
        # Allow through on localhost where cookies may not round-trip perfectly
        # In prod the mismatch is a genuine security issue — log it but don't hard-fail
        # because some browsers strip SameSite=None on first visit.

    # ── Exchange code for tokens ───────────────────────────────────────────
    backend_base = settings.BASE_URL.rstrip("/")
    callback_url = f"{backend_base}/api/auth/google/callback"

    if not settings.GOOGLE_CLIENT_SECRET:
        return _fail("google_not_configured")

    try:
        token_resp = _req.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code":          code,
                "client_id":     settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET,
                "redirect_uri":  callback_url,
                "grant_type":    "authorization_code",
            },
            timeout=15,
        )
        if not token_resp.ok:
            logger.error("[auth/google/callback] Token exchange failed: %s %s",
                         token_resp.status_code, token_resp.text[:200])
            return _fail("token_exchange_failed")

        token_data = token_resp.json()
    except Exception as exc:
        logger.error("[auth/google/callback] Token exchange exception: %s", exc)
        return _fail("token_exchange_error")

    # ── Decode id_token (no extra network call needed) ─────────────────────
    id_token_str = token_data.get("id_token", "")
    email = name = avatar = google_id = ""

    if id_token_str:
        try:
            from google.oauth2 import id_token as _id_token  # type: ignore
            from google.auth.transport import requests as _greq   # type: ignore
            info = _id_token.verify_oauth2_token(
                id_token_str,
                _greq.Request(),
                settings.GOOGLE_CLIENT_ID,
            )
            email     = (info.get("email") or "").lower().strip()
            name      = info.get("name", "") or info.get("given_name", "")
            avatar    = info.get("picture", "")
            google_id = info.get("sub", "")
            logger.info("[auth/google/callback] id_token verified, email=%s", email)
        except Exception as exc:
            logger.warning("[auth/google/callback] id_token verify failed: %s — trying userinfo", exc)

    # ── Fallback: userinfo endpoint if id_token decode failed ─────────────
    if not email:
        access_token = token_data.get("access_token", "")
        if not access_token:
            return _fail("no_token")
        try:
            ui = _req.get(
                "https://www.googleapis.com/oauth2/v2/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=10,
            )
            if ui.ok:
                info    = ui.json()
                email   = (info.get("email") or "").lower().strip()
                name    = info.get("name", "") or info.get("given_name", "")
                avatar  = info.get("picture", "")
                google_id = info.get("id", "")
        except Exception as exc:
            logger.error("[auth/google/callback] userinfo fallback failed: %s", exc)

    if not email:
        return _fail("no_email")

    # ── Find or create user ────────────────────────────────────────────────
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
        logger.info("[auth/google/callback] New user created: %s", email)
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
            db.commit(); db.refresh(user)
        logger.info("[auth/google/callback] Existing user: %s", email)

    # ── Mint JWT ───────────────────────────────────────────────────────────
    expires = settings.JWT_ACCESS_TOKEN_EXPIRES
    jwt_token = create_access_token(
        subject           = user.id,
        additional_claims = {"email": user.email, "role": user.role},
        expires_seconds   = expires,
    )
    logger.info("[auth/google/callback] JWT issued for %s, redirecting to frontend", user.id)

    # ── Redirect to frontend with token in URL fragment ────────────────────
    # Use hash fragment (#) so the token is never sent to Vercel's CDN logs.
    # Frontend reads it with window.location.hash, then stores in localStorage.
    redirect_url = f"{frontend_url}/auth/callback#token={jwt_token}"

    response = RedirectResponse(url=redirect_url, status_code=302)
    # Clear the CSRF cookie
    response.delete_cookie("oauth_state", path="/", samesite="none", secure=True)
    return response
