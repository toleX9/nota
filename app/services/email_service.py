"""
app/services/email_service.py

Centralised transactional email service backed by Brevo (Sendinblue).

Usage
-----
    from app.services.email_service import email_service

    email_service.send_welcome(user_email, user_name)
    email_service.send_password_reset(user_email, user_name, reset_token)
    email_service.send_verification(user_email, user_name, verification_token)

    # Generic send — for future notifications
    email_service.send(
        to_email   = "user@example.com",
        subject    = "Your flashcards are ready",
        html_body  = "<p>...</p>",
        text_body  = "...",
    )

Design principles
-----------------
* Never raises — email failures are logged but never crash the caller.
* All config read from env via Settings; fails gracefully if misconfigured.
* HTML templates live in app/templates/emails/ (base + per-email files).
* No hardcoded values — everything flows from Settings or call args.
"""
from __future__ import annotations

import logging
import os
import re
import secrets
import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from string import Template
from typing import Optional

logger = logging.getLogger(__name__)

# ── Template directory ────────────────────────────────────────────────────────
_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates" / "emails"


# ── Template renderer ─────────────────────────────────────────────────────────

def _render_template(template_name: str, **variables: str) -> str:
    """
    Load an HTML partial from templates/emails/<name>.html,
    inject it into _base.html, and substitute all {{key}} placeholders.

    Returns the final HTML string.
    """
    base_path = _TEMPLATES_DIR / "_base.html"
    body_path = _TEMPLATES_DIR / template_name

    if not base_path.exists():
        raise FileNotFoundError(f"Email base template not found: {base_path}")
    if not body_path.exists():
        raise FileNotFoundError(f"Email template not found: {body_path}")

    base_html = base_path.read_text(encoding="utf-8")
    body_html = body_path.read_text(encoding="utf-8")

    # Substitute body-specific variables first
    for key, value in variables.items():
        body_html = body_html.replace("{{" + key + "}}", str(value))

    # Embed rendered body into base
    html = base_html.replace("{{body_content}}", body_html)

    # Substitute base-level variables
    for key, value in variables.items():
        html = html.replace("{{" + key + "}}", str(value))

    # Fill remaining base placeholders with defaults
    html = html.replace("{{year}}", str(datetime.now().year))
    html = html.replace("{{frontend_url}}", variables.get("frontend_url", "#"))
    html = html.replace(
        "{{unsubscribe_note}}",
        "You received this email because you signed up for NotaAI.",
    )

    return html


def _strip_html(html: str) -> str:
    """Very simple HTML → plain text fallback (strips all tags)."""
    text = re.sub(r"<[^>]+>", "", html)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ── Brevo sender ──────────────────────────────────────────────────────────────

class EmailService:
    """
    Thin wrapper around the Brevo (sib-api-v3-sdk) transactional email API.

    The service is intentionally lazy — it only initialises the Brevo client
    the first time send() is called, so misconfiguration doesn't crash startup.
    """

    def __init__(self) -> None:
        self._configured: bool | None = None  # None = not checked yet
        self._api_instance = None

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _init_client(self) -> bool:
        """
        Lazily initialise the Brevo API client.
        Returns True if ready, False otherwise.
        """
        if self._configured is True:
            return True
        if self._configured is False:
            return False

        try:
            from app.core.config import get_settings
            settings = get_settings()

            if not settings.BREVO_API_KEY:
                logger.warning("[email] BREVO_API_KEY not set — email delivery disabled")
                self._configured = False
                return False

            if not settings.EMAIL_FROM:
                logger.warning("[email] EMAIL_FROM not set — email delivery disabled")
                self._configured = False
                return False

            import sib_api_v3_sdk  # type: ignore
            configuration = sib_api_v3_sdk.Configuration()
            configuration.api_key["api-key"] = settings.BREVO_API_KEY
            api_client = sib_api_v3_sdk.ApiClient(configuration)
            self._api_instance = sib_api_v3_sdk.TransactionalEmailsApi(api_client)
            self._configured = True
            logger.info("[email] Brevo client initialised (from=%s)", settings.EMAIL_FROM)
            return True

        except ImportError:
            logger.error(
                "[email] sib-api-v3-sdk not installed. "
                "Run: pip install sib-api-v3-sdk"
            )
            self._configured = False
            return False
        except Exception as exc:
            logger.error("[email] Failed to initialise Brevo client: %s", exc)
            self._configured = False
            return False

    def _get_settings(self):
        from app.core.config import get_settings
        return get_settings()

    # ── Public API ────────────────────────────────────────────────────────────

    def send(
        self,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: Optional[str] = None,
        to_name: Optional[str] = None,
    ) -> bool:
        """
        Send a transactional email via Brevo.

        Parameters
        ----------
        to_email  : recipient email address
        subject   : email subject line
        html_body : full HTML content
        text_body : plain-text fallback (auto-generated if None)
        to_name   : optional display name for the recipient

        Returns True on success, False on any failure.
        Never raises.
        """
        if not self._init_client():
            logger.warning(
                "[email] Skipping delivery (not configured) to=%s subject=%r",
                to_email, subject,
            )
            return False

        if not to_email or "@" not in to_email:
            logger.warning("[email] Invalid recipient address: %r", to_email)
            return False

        if text_body is None:
            text_body = _strip_html(html_body)

        settings = self._get_settings()

        try:
            import sib_api_v3_sdk  # type: ignore

            recipient = sib_api_v3_sdk.SendSmtpEmailTo(
                email=to_email,
                name=to_name or to_email.split("@")[0],
            )
            sender = sib_api_v3_sdk.SendSmtpEmailSender(
                email=settings.EMAIL_FROM,
                name=settings.EMAIL_FROM_NAME,
            )
            email_obj = sib_api_v3_sdk.SendSmtpEmail(
                sender=sender,
                to=[recipient],
                subject=subject,
                html_content=html_body,
                text_content=text_body,
            )

            self._api_instance.send_transac_email(email_obj)
            logger.info(
                "[email] Sent %r to %s",
                subject, to_email,
            )
            return True

        except Exception as exc:
            # Log the error type and message but never the API key or token content
            logger.error(
                "[email] Failed to send %r to %s: %s: %s",
                subject, to_email, type(exc).__name__, str(exc)[:200],
            )
            return False

    # ── Named senders ─────────────────────────────────────────────────────────

    def send_welcome(self, to_email: str, name: str) -> bool:
        """
        Send welcome email after successful signup.
        Non-fatal — returns False without raising if delivery fails.
        """
        settings = self._get_settings()
        display  = name or to_email.split("@")[0]

        try:
            html_body = _render_template(
                "welcome.html",
                name         = display,
                cta_url      = f"{settings.FRONTEND_URL}/upload",
                subject      = "Welcome to NotaAI",
                frontend_url = settings.FRONTEND_URL,
            )
        except Exception as exc:
            logger.error("[email] Template render failed (welcome): %s", exc)
            # Fallback inline HTML
            html_body = (
                f"<p>Hi {display},</p>"
                f"<p>Welcome to NotaAI! Visit <a href='{settings.FRONTEND_URL}/upload'>"
                f"your dashboard</a> to upload your first document.</p>"
            )

        return self.send(
            to_email  = to_email,
            subject   = "Welcome to NotaAI 🎉",
            html_body = html_body,
            to_name   = display,
        )

    def send_verification_email(
        self,
        to_email: str,
        name: str,
        verification_token: str,
    ) -> bool:
        """
        Send email verification link.
        Token is raw (unhashed) — the link must be verified server-side.
        """
        settings = self._get_settings()
        display  = name or to_email.split("@")[0]
        verify_url = (
            f"{settings.FRONTEND_URL}/verify-email?token={verification_token}"
            f"&email={to_email}"
        )

        try:
            html_body = _render_template(
                "verify_email.html",
                name             = display,
                verification_url = verify_url,
                subject          = "Verify your email",
                frontend_url     = settings.FRONTEND_URL,
            )
        except Exception as exc:
            logger.error("[email] Template render failed (verify_email): %s", exc)
            html_body = (
                f"<p>Hi {display}, please verify your email: "
                f"<a href='{verify_url}'>{verify_url}</a></p>"
            )

        return self.send(
            to_email  = to_email,
            subject   = "Verify your NotaAI email address",
            html_body = html_body,
            to_name   = display,
        )

    def send_password_reset(
        self,
        to_email: str,
        name: str,
        reset_token: str,
        expires_at: datetime,
    ) -> bool:
        """
        Send password-reset email.
        reset_token is the RAW token (not the stored hash).
        """
        settings   = self._get_settings()
        display    = name or to_email.split("@")[0]
        reset_url  = (
            f"{settings.FRONTEND_URL}/reset-password"
            f"?token={reset_token}&email={to_email}"
        )
        expires_str = expires_at.strftime("%d %b %Y at %H:%M UTC")

        try:
            html_body = _render_template(
                "reset_password.html",
                name         = display,
                reset_url    = reset_url,
                expires_at   = expires_str,
                subject      = "Reset your password",
                frontend_url = settings.FRONTEND_URL,
            )
        except Exception as exc:
            logger.error("[email] Template render failed (reset_password): %s", exc)
            html_body = (
                f"<p>Hi {display}, reset your password: "
                f"<a href='{reset_url}'>{reset_url}</a></p>"
            )

        return self.send(
            to_email  = to_email,
            subject   = "Reset your NotaAI password",
            html_body = html_body,
            to_name   = display,
        )


# ── Singleton ─────────────────────────────────────────────────────────────────

email_service = EmailService()


# ── Token helpers ──────────────────────────────────────────────────────────────

def generate_secure_token(nbytes: int = 32) -> str:
    """
    Generate a URL-safe random token.
    Returns the RAW token — hash it before persisting.
    """
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_token: str) -> str:
    """
    One-way hash of a raw token for safe DB storage.
    Uses SHA-256; tokens are already high-entropy so no salt is needed.
    """
    return hashlib.sha256(raw_token.encode()).hexdigest()


def generate_verification_token() -> tuple[str, str]:
    """
    Returns (raw_token, hashed_token).
    Store hashed_token in DB; send raw_token in the email link.
    """
    raw    = generate_secure_token()
    hashed = hash_token(raw)
    return raw, hashed


def password_reset_expiry(minutes: int = 30) -> datetime:
    """Return a UTC datetime 30 minutes from now."""
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)
