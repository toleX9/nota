from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.database import engine
# Item 2: init Sentry before anything else
from app.core.sentry import init_sentry
init_sentry()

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
    # Always add FRONTEND_URL if set (production Vercel URL)
    if settings.FRONTEND_URL and settings.FRONTEND_URL not in origins:
        origins.append(settings.FRONTEND_URL)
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
        import os as _os
        if _os.environ.get("RAILWAY_ENVIRONMENT"):
            logger.info("Running on Railway environment: %s", _os.environ.get("RAILWAY_ENVIRONMENT"))

    # ── Health ────────────────────────────────────────────────────────────────
    @app.get("/health", tags=["Meta"])
    def health():
        return {"status": "ok"}

    # ── Routers ───────────────────────────────────────────────────────────────
    # Uses safe_include: one failing import never kills all other routes.
    # Every failure is logged as ✗ so Railway logs show exactly what broke.

    API_PREFIX = "/api"

    def safe_include(module_path: str, attr: str, prefix: str, tags: list | None = None):
        """Import and register a router safely — log error but never crash startup."""
        try:
            mod = __import__(module_path, fromlist=[attr])
            router_obj = getattr(mod, attr)
            app.include_router(router_obj, prefix=prefix, tags=tags or [])
            logger.info("✓ Registered: %s.%s  →  %s", module_path, attr, prefix)
        except Exception as exc:
            logger.error("✗ FAILED to register %s.%s: %s", module_path, attr, exc)

    safe_include("app.api.auth",              "router",       API_PREFIX)
    safe_include("app.api.documents",         "router",       API_PREFIX)
    safe_include("app.api.dashboard",         "router",       API_PREFIX)
    safe_include("app.api.flashcards",        "cards_router", API_PREFIX)
    safe_include("app.api.flashcards",        "sets_router",  API_PREFIX)
    safe_include("app.api.workspace",         "router",       API_PREFIX)
    safe_include("app.routers.billing",       "router",       API_PREFIX)
    safe_include("app.routers.qa",            "router",       "/api/qa",  ["Q&A"])
    safe_include("app.api.cloudinary_routes", "router",       API_PREFIX)

    # Mount the uploads directory
    from fastapi.staticfiles import StaticFiles
    import os
    upload_dir = os.path.join(os.getcwd(), os.getenv("UPLOAD_DIR", "uploads"))
    os.makedirs(upload_dir, exist_ok=True)
    app.mount(f"/{os.getenv('UPLOAD_DIR', 'uploads')}", StaticFiles(directory=upload_dir), name="uploads")

    return app


app = create_app()


# ── Route audit — runs AFTER all routers are registered ────────────────────
# Defined outside create_app() so it fires after the app is fully built.

@app.on_event("startup")
async def log_all_routes() -> None:
    api_routes = [
        r for r in app.routes if getattr(r, "methods", None)
    ]
    logger.info("Total routes registered: %d", len(api_routes))
    for route in api_routes:
        methods = ",".join(sorted(route.methods))   # type: ignore[arg-type]
        logger.info("  %-30s  %s", methods, route.path)