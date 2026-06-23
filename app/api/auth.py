from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token, get_password_hash, verify_password
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.token import AuthResponse
from app.schemas.user import UserCreate, UserLogin, UserOut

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
