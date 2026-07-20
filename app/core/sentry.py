"""
backend/app/core/sentry.py

Sentry initialisation for FastAPI.
Call init_sentry() at the top of main.py, BEFORE app = FastAPI() is created.

The FastAPI integration is enabled automatically when the fastapi package is
present — no manual integration list needed (Sentry SDK >= 1.x auto-detects it).
"""
from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)


def init_sentry() -> None:
    """
    Initialise the Sentry SDK.
    No-ops silently when SENTRY_DSN is not set (local dev without Sentry).
    """
    dsn = os.getenv("SENTRY_DSN", "").strip()
    if not dsn:
        logger.debug("[sentry] SENTRY_DSN not set — Sentry disabled")
        return

    try:
        import sentry_sdk

        sentry_sdk.init(
            dsn=dsn,
            # Captures request headers, user IP, etc. — matches Sentry's quick-start guide.
            # Our before_send still strips passwords/tokens from request bodies.
            send_default_pii=True,
            # 1.0 = capture every transaction (good for initial verification).
            # Set SENTRY_TRACES_SAMPLE_RATE=0.1 in Railway env vars after confirming.
            traces_sample_rate=float(
                os.getenv("SENTRY_TRACES_SAMPLE_RATE", "1.0")
            ),
            environment=os.getenv("APP_ENV", "development"),
            release=os.getenv("GIT_SHA"),
            before_send=_before_send,
        )

        logger.info(
            "[sentry] initialised — env=%s traces=%.1f",
            os.getenv("APP_ENV", "development"),
            float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "1.0")),
        )

    except ImportError:
        logger.warning(
            "[sentry] sentry-sdk not installed — "
            "run: pip install 'sentry-sdk[fastapi]'"
        )


def _before_send(event: dict, hint: dict) -> dict | None:  # type: ignore[type-arg]
    """Strip sensitive fields from request bodies before sending to Sentry."""
    req = event.get("request", {})
    data = req.get("data")

    if isinstance(data, str):
        try:
            import json
            body = json.loads(data)
            for field in ("password", "token", "email", "access_token", "refresh_token"):
                body.pop(field, None)
            req["data"] = json.dumps(body)
        except Exception:
            pass
    elif isinstance(data, dict):
        for field in ("password", "token", "email", "access_token", "refresh_token"):
            data.pop(field, None)

    return event
