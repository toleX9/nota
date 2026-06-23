from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from jose import JWTError, jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, InvalidHashError
import logging

from app.core.config import get_settings

logger = logging.getLogger(__name__)

ph = PasswordHasher()


def get_password_hash(password: str) -> str:
    return ph.hash(password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    if password_hash.startswith("$2"):
        logger.warning("Detected legacy bcrypt hash. Rejecting since we migrated to Argon2.")
        return False
        
    try:
        return ph.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_access_token(subject: str, additional_claims: Optional[Dict[str, Any]] = None, expires_seconds: Optional[int] = None) -> str:
    """
    Create a signed JWT access token.

    subject: typically the user id (sub claim)
    additional_claims: any extra claims to include (role, email, etc.)
    expires_seconds: override default expiry in seconds
    """
    settings = get_settings()
    expire_delta = timedelta(seconds=expires_seconds or settings.JWT_ACCESS_TOKEN_EXPIRES)
    now = datetime.now(timezone.utc)
    expire = now + expire_delta

    to_encode: Dict[str, Any] = {"sub": subject, "iat": int(now.timestamp()), "exp": int(expire.timestamp())}
    if additional_claims:
        to_encode.update(additional_claims)

    encoded_jwt = jwt.encode(to_encode, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)
    return encoded_jwt


def decode_token(token: str) -> Optional[Dict[str, Any]]:
    """
    Decode a JWT token and return its claims if valid; otherwise return None.
    """
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
        return payload
    except JWTError:
        return None