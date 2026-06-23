from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.database import engine

# Ensure models are imported so Alembic/SQLAlchemy metadata is fully populated
from app.models import user as _models_user        # noqa: F401
from app.models import document as _models_document  # noqa: F401
from app.models import flashcard as _models_flashcard # noqa: F401  registers Flashcard + FlashcardSet
from app.models import study_content as _models_study_content  # noqa: F401  registers Summary/Quiz/StudyGuide
from app.models import payment as _models_payment  # noqa: F401  registers Payment
from app.models import qa_models  # noqa: F401
from app.models import vector_meta  # noqa: F401
from app.models import activity as _models_activity  # noqa: F401

# Routers
from app.api.auth import router as auth_router
from app.api.documents import router as documents_router

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("studynote.api")


def create_app() -> FastAPI:
    try:
        get_settings.cache_clear()  # type: ignore[attr-defined]
    except Exception:
        pass

    settings = get_settings()

    app = FastAPI(
        title="AI Study Note Tool API",
        version="0.2.1",
        docs_url="/docs",
        redoc_url="/redoc",
    )

    # ── CORS ──────────────────────────────────────────────────────────────────
    origins = [o.strip() for o in settings.FRONTEND_ORIGINS.split(",") if o.strip()]
    logger.info("CORS allow_origins parsed: %s", origins)

    allow_all = getattr(settings, "CORS_ALLOW_ALL", False)
    if allow_all:
        logger.warning("CORS_ALLOW_ALL=true — restricting before production.")
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_credentials=False,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    else:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    # ── Startup ───────────────────────────────────────────────────────────────
    @app.on_event("startup")
    def on_startup() -> None:
        logger.info("Startup: FRONTEND_ORIGINS=%s", settings.FRONTEND_ORIGINS)
        logger.info("Startup: CORS allow_origins=%s", origins)
        logger.info(
            "Database: %s",
            engine.url.render_as_string(hide_password=True),
        )
        # Schema is managed by Alembic — run `alembic upgrade head` before starting

    # ── Health ────────────────────────────────────────────────────────────────
    @app.get("/health", tags=["Meta"])
    def health():
        return {"status": "ok"}

    # ── Routers ───────────────────────────────────────────────────────────────
    # ✅ FIX: all routes were registered without the /api prefix, so every
    # request to /api/... returned 404. Adding prefix="/api" here means:
    from app.api.auth import router as auth_router
    from app.api.documents import router as documents_router
    from app.api.dashboard import router as dashboard_router
    from app.api.flashcards import cards_router as flashcards_router, sets_router as flashcard_sets_router
    from app.api.workspace import router as workspace_router
    from app.routers import qa as qa_router
    from app.routers.billing import router as billing_router
    from app.api.cloudinary_routes import router as cloudinary_router

    from fastapi.staticfiles import StaticFiles
    import os

    API_PREFIX = "/api"
    app.include_router(auth_router,              prefix=API_PREFIX)
    app.include_router(documents_router,         prefix=API_PREFIX)
    app.include_router(dashboard_router,         prefix=API_PREFIX)
    app.include_router(flashcards_router,        prefix=API_PREFIX)
    app.include_router(flashcard_sets_router,    prefix=API_PREFIX)
    app.include_router(workspace_router,         prefix=API_PREFIX)
    app.include_router(billing_router,           prefix=API_PREFIX)
    app.include_router(qa_router.router,         prefix="/api/qa", tags=["Q&A"])
    app.include_router(cloudinary_router,        prefix=API_PREFIX)

    # Mount the uploads directory
    upload_dir = os.path.join(os.getcwd(), os.getenv("UPLOAD_DIR", "uploads"))
    os.makedirs(upload_dir, exist_ok=True)
    app.mount(f"/{os.getenv('UPLOAD_DIR', 'uploads')}", StaticFiles(directory=upload_dir), name="uploads")

    # Log every registered route on startup (helpful for debugging)
    @app.on_event("startup")
    def log_routes() -> None:
        logger.info("Registered routes:")
        for route in app.routes:
            methods = getattr(route, "methods", None)
            if methods:
                logger.info("  %s  %s", ",".join(sorted(methods)), route.path)

    return app


app = create_app()