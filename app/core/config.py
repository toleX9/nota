import os
from functools import lru_cache
from pathlib import Path
from typing import List

from dotenv import load_dotenv

# Resolve paths relative to this file (backend/app/core/config.py)
# so the DB is always found regardless of which directory uvicorn is launched from
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent  # → .../backend/

# Load .env from the backend root
load_dotenv(BACKEND_DIR / ".env", override=False)


def _resolve_db_url(url: str) -> str:
    """
    If DATABASE_URL is a relative SQLite path (sqlite:///./...), resolve it
    to an absolute path anchored at the backend directory.
    This prevents a second empty DB being created when uvicorn is launched
    from a parent directory.
    """
    if url.startswith("sqlite:///") and not url.startswith("sqlite:////"):
        # Extract the relative part after sqlite:///
        rel = url[len("sqlite:///"):]
        if rel.startswith("./") or not os.path.isabs(rel):
            abs_path = (BACKEND_DIR / rel.lstrip("./")).resolve()
            return f"sqlite:///{abs_path}"
    return url


class Settings:
    # App
    APP_ENV: str = os.getenv("APP_ENV", "development")
    BASE_URL: str = os.getenv("BASE_URL", "http://localhost:8000")
    PORT: int = int(os.getenv("PORT", "8000"))

    # Database — resolved to absolute path for SQLite
    DATABASE_URL: str = _resolve_db_url(
        os.getenv("DATABASE_URL", "sqlite:///./nota.db")
    )

    # CORS — always include localhost for local dev testing even in production
    FRONTEND_ORIGINS: str = os.getenv(
        "FRONTEND_ORIGINS",
        "http://localhost:5173,http://localhost:8080,http://localhost:3000,https://study-smart-nota.vercel.app",
    )
    CORS_ALLOW_ALL: bool = os.getenv("CORS_ALLOW_ALL", "false").lower() == "true"

    # JWT
    JWT_SECRET: str = os.getenv("JWT_SECRET", os.getenv("SECRET_KEY", "change-me-in-prod"))
    JWT_ALGORITHM: str = os.getenv("JWT_ALGORITHM", "HS256")
    JWT_ACCESS_TOKEN_EXPIRES: int = int(os.getenv("JWT_ACCESS_TOKEN_EXPIRES", "3600"))

    # Storage (S3 / MinIO)
    S3_ENDPOINT: str = os.getenv("S3_ENDPOINT", "http://localhost:9000")
    S3_BUCKET: str = os.getenv("S3_BUCKET", "studynote-docs")
    S3_ACCESS_KEY: str = os.getenv("S3_ACCESS_KEY", "minioadmin")
    S3_SECRET_KEY: str = os.getenv("S3_SECRET_KEY", "minioadmin")
    S3_REGION: str = os.getenv("S3_REGION", "us-east-1")
    SIGNED_URL_EXPIRY: int = int(os.getenv("SIGNED_URL_EXPIRY", "900"))
    S3_USE_PATH_STYLE: bool = os.getenv("S3_USE_PATH_STYLE", "true").lower() == "true"

    # Rate limits
    RATE_LIMIT_LOGIN_PER_MIN: int = int(os.getenv("RATE_LIMIT_LOGIN_PER_MIN", "30"))

    # Cloudinary (media pipeline)
    CLOUDINARY_CLOUD_NAME: str = os.getenv("CLOUDINARY_CLOUD_NAME", "")
    CLOUDINARY_API_KEY: str    = os.getenv("CLOUDINARY_API_KEY", "")
    CLOUDINARY_API_SECRET: str = os.getenv("CLOUDINARY_API_SECRET", "")

    # Paystack billing
    PAYSTACK_SECRET_KEY: str  = os.getenv("PAYSTACK_SECRET_KEY", "")
    PAYSTACK_PUBLIC_KEY: str  = os.getenv("PAYSTACK_PUBLIC_KEY", "")
    PAYSTACK_WEBHOOK_SECRET: str = os.getenv("PAYSTACK_WEBHOOK_SECRET", "")
    FRONTEND_URL: str         = os.getenv("FRONTEND_URL", "http://localhost:8080")

    # Email (Brevo / Sendinblue)
    # Accepts both naming conventions:
    #   BREVO_API_KEY  (what Railway CLI sets)
    #   EMAIL_FROM     / BREVO_FROM_EMAIL  (either works)
    #   EMAIL_FROM_NAME / BREVO_FROM_NAME  (either works)
    BREVO_API_KEY: str   = os.getenv("BREVO_API_KEY", "")
    EMAIL_FROM: str      = os.getenv("EMAIL_FROM", os.getenv("BREVO_FROM_EMAIL", ""))
    EMAIL_FROM_NAME: str = os.getenv("EMAIL_FROM_NAME", os.getenv("BREVO_FROM_NAME", "NotaAI"))

    # Google OAuth
    GOOGLE_CLIENT_ID:     str = os.getenv("GOOGLE_CLIENT_ID", "")
    GOOGLE_CLIENT_SECRET: str = os.getenv("GOOGLE_CLIENT_SECRET", "")

    @property
    def cloudinary_configured(self) -> bool:
        return bool(self.CLOUDINARY_CLOUD_NAME and self.CLOUDINARY_API_KEY and self.CLOUDINARY_API_SECRET)

    @property
    def cors_origins(self) -> List[str]:
        return [o.strip() for o in self.FRONTEND_ORIGINS.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()