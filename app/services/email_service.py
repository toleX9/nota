"""
app/services/email_service.py

Centralised transactional email service backed by Brevo REST API.

Uses direct HTTP (requests library) instead of sib-api-v3-sdk to avoid
timeout and SSL issues on Railway. The SDK wraps the same REST endpoints.

Usage
-----
    from app.services.email_service import (
        send_verification_email,
        send_reset_email,
        send_welcome_email,
        send_password_changed_email,
        generate_secure_token,
        hash_token,
    )

Rules
-----
* All sends are non-fatal — log errors, never raise to callers.
* Config read from env via Settings (accepts BREVO_FROM_EMAIL alias).
* No hardcoded values anywhere.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests as _requests

logger = logging.getLogger(__name__)

# ── Config (read fresh on each call so Railway env vars are always current) ───

def _cfg():
    """Return Brevo config tuple: (api_key, from_email, from_name, frontend_url)."""
    from app.core.config import get_settings
    s = get_settings()
    return (
        s.BREVO_API_KEY,
        s.EMAIL_FROM,        # accepts BREVO_FROM_EMAIL alias via config.py
        s.EMAIL_FROM_NAME,   # accepts BREVO_FROM_NAME alias
        s.FRONTEND_URL,
    )


# ── Core send function ─────────────────────────────────────────────────────────

def _send_email(
    to_email: str,
    to_name: str,
    subject: str,
    html: str,
    text: Optional[str] = None,
) -> bool:
    """
    Send a transactional email via Brevo REST API.

    Returns True on success, False on any failure. Never raises.
    """
    api_key, from_email, from_name, _ = _cfg()

    if not api_key:
        logger.error("[email] BREVO_API_KEY not set — email not sent to %s", to_email)
        return False

    if not from_email:
        logger.error("[email] EMAIL_FROM / BREVO_FROM_EMAIL not set — email not sent")
        return False

    if not to_email or "@" not in to_email:
        logger.warning("[email] Invalid recipient: %r", to_email)
        return False

    # Auto plain-text fallback
    if text is None:
        text = re.sub(r"<[^>]+>", "", html).strip()

    payload = {
        "sender":      {"name": from_name, "email": from_email},
        "to":          [{"email": to_email, "name": to_name or to_email.split("@")[0]}],
        "subject":     subject,
        "htmlContent": html,
        "textContent": text,
    }

    try:
        r = _requests.post(
            "https://api.brevo.com/v3/smtp/email",
            headers={
                "api-key":      api_key,
                "Content-Type": "application/json",
                "Accept":       "application/json",
            },
            json=payload,
            timeout=15,
        )
        if r.status_code in (200, 201):
            logger.info("[email] Sent %r to %s (msgId=%s)",
                        subject, to_email, r.json().get("messageId", "?"))
            return True
        else:
            logger.error("[email] Brevo rejected %r to %s: %s — %s",
                         subject, to_email, r.status_code, r.text[:300])
            return False
    except Exception as exc:
        logger.error("[email] Send exception for %s: %s: %s",
                     to_email, type(exc).__name__, str(exc)[:200])
        return False


# ── Email templates ────────────────────────────────────────────────────────────

def _base(body: str, frontend_url: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" /><meta name="viewport" content="width=device-width,initial-scale=1"/>
<style>
  body{{margin:0;padding:0;background:#FAF9F7;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif}}
  .wrap{{max-width:560px;margin:40px auto;background:#fff;border-radius:14px;border:1px solid #E6E1D8;overflow:hidden;box-shadow:0 4px 20px rgba(0,0,0,.07)}}
  .hdr{{background:#fff;border-bottom:1px solid #F0EDE8;padding:24px 36px;text-align:center}}
  .logo{{font-size:20px;font-weight:800;color:#1F1F1F;text-decoration:none;letter-spacing:-.03em}}
  .logo span{{color:#D97706}}
  .body{{padding:36px}}
  .h2{{font-size:21px;font-weight:700;color:#1F1F1F;margin:0 0 14px;letter-spacing:-.02em}}
  p{{font-size:15px;line-height:1.7;color:#4A4A4A;margin:0 0 14px}}
  .btn{{display:inline-block;background:#D97706;color:#fff!important;padding:13px 30px;border-radius:9px;text-decoration:none;font-weight:600;font-size:15px;margin:18px 0}}
  .note{{font-size:13px;color:#9E9E9E;line-height:1.6}}
  ul{{padding-left:18px;margin:0 0 14px}}
  li{{font-size:14px;line-height:2;color:#4A4A4A}}
  .ftr{{background:#F5F3EF;border-top:1px solid #E6E1D8;padding:20px 36px;text-align:center}}
  .ftr p{{font-size:12px;color:#9E9E9E;margin:0 0 3px}}
  .ftr a{{color:#D97706;text-decoration:none}}
  @media(max-width:600px){{.body{{padding:22px 18px!important}}.hdr{{padding:18px!important}}}}
</style>
</head>
<body>
<div class="wrap">
  <div class="hdr"><a href="{frontend_url}" class="logo">Nota<span>AI</span></a></div>
  <div class="body">{body}</div>
  <div class="ftr">
    <p><strong>NotaAI</strong> — Your AI Study Assistant</p>
    <p>Questions? <a href="mailto:support@notaai.com">support@notaai.com</a></p>
    <p style="margin-top:6px;">You received this email because you signed up for NotaAI.</p>
    <p>&copy; {datetime.now().year} NotaAI. All rights reserved.</p>
  </div>
</div>
</body></html>"""


def send_welcome_email(to_email: str, name: str) -> bool:
    """Send welcome email after account creation."""
    _, _, _, frontend_url = _cfg()
    display = name or to_email.split("@")[0]
    body = f"""
<h2 class="h2">Welcome to NotaAI, {display}! 🎉</h2>
<p>You've just unlocked a smarter way to study. Upload any document and AI will instantly generate:</p>
<ul>
  <li>📝 <strong>Summary</strong> — key points in seconds</li>
  <li>🃏 <strong>Flashcards</strong> — auto-generated from your notes</li>
  <li>❓ <strong>Quiz</strong> — multiple-choice questions on demand</li>
  <li>📖 <strong>Study Guide</strong> — structured revision material</li>
  <li>💬 <strong>Ask AI</strong> — chat with your documents like a tutor</li>
</ul>
<p>Ready? Upload your first document and let AI do the hard work.</p>
<div style="text-align:center">
  <a href="{frontend_url}/upload" class="btn">Upload Your First Document</a>
</div>
<p class="note">Your free plan includes 2 documents with full Flashcard access. Upgrade to Pro for unlimited everything.</p>
"""
    return _send_email(to_email, display, "Welcome to NotaAI 🎉", _base(body, frontend_url))


def send_verification_email(to_email: str, name: str, verify_url: str) -> bool:
    """Send email address verification link."""
    _, _, _, frontend_url = _cfg()
    display = name or to_email.split("@")[0]
    body = f"""
<h2 class="h2">Verify your email address</h2>
<p>Hi {display}, thanks for signing up for NotaAI. Click the button below to verify your email.</p>
<div style="text-align:center">
  <a href="{verify_url}" class="btn">Verify Email Address</a>
</div>
<div style="background:#FEF3C7;border:1px solid #FDE68A;border-radius:9px;padding:13px 16px;margin:18px 0">
  <p style="color:#92400E;margin:0;font-size:13.5px">
    This link expires in <strong>24 hours</strong>. If you didn't create a NotaAI account, ignore this email.
  </p>
</div>
<p class="note">If the button doesn't work, copy and paste this link:<br/>
<span style="color:#D97706;word-break:break-all">{verify_url}</span></p>
"""
    return _send_email(to_email, display, "Verify your NotaAI email address", _base(body, frontend_url))


def send_reset_email(to_email: str, reset_url: str, expires_at: Optional[str] = None) -> bool:
    """Send password reset email."""
    api_key, from_email, _, frontend_url = _cfg()

    # Loud warning so Railway logs make it obvious when config is missing
    if not api_key:
        logger.error("[email/reset] BREVO_API_KEY not set — reset email NOT sent to %s", to_email)
        return False
    if not from_email:
        logger.error("[email/reset] EMAIL_FROM not set — reset email NOT sent to %s", to_email)
        return False

    exp_note = f"This link expires at <strong>{expires_at} UTC</strong>." if expires_at else "This link expires in 30 minutes."
    body = f"""
<h2 class="h2">Reset your password</h2>
<p>We received a request to reset the password for your NotaAI account. Click below to choose a new password.</p>
<div style="text-align:center">
  <a href="{reset_url}" class="btn">Reset Password</a>
</div>
<div style="background:#FEF3C7;border:1px solid #FDE68A;border-radius:9px;padding:13px 16px;margin:18px 0">
  <p style="color:#92400E;margin:0;font-size:13.5px">
    {exp_note} This link can only be used once.<br/>
    If you didn't request this, you can safely ignore this email.
  </p>
</div>
<p class="note">If the button doesn't work, copy and paste this link:<br/>
<span style="color:#D97706;word-break:break-all">{reset_url}</span></p>
"""
    return _send_email(to_email, "", "Reset your NotaAI password", _base(body, frontend_url))


def send_password_changed_email(to_email: str, name: str) -> bool:
    """Security alert — sent after a successful password reset."""
    _, _, _, frontend_url = _cfg()
    display = name or to_email.split("@")[0]
    body = f"""
<h2 class="h2">Your password was changed</h2>
<p>Hi {display}, your NotaAI password was successfully updated.</p>
<p>If you made this change, no action is needed.</p>
<p class="note">If you did <strong>not</strong> make this change, please contact us immediately at
<a href="mailto:support@notaai.com" style="color:#D97706">support@notaai.com</a>.</p>
"""
    return _send_email(to_email, display, "Your NotaAI password was changed", _base(body, frontend_url))


# ── Token helpers ──────────────────────────────────────────────────────────────

def generate_secure_token(nbytes: int = 32) -> str:
    """Generate a URL-safe random token. Returns RAW token — hash before storing."""
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_token: str) -> str:
    """SHA-256 hash of a raw token for safe DB storage."""
    return hashlib.sha256(raw_token.encode()).hexdigest()


def generate_verification_token() -> tuple[str, str]:
    """Returns (raw_token, hashed_token). Store hash; send raw in link."""
    raw    = generate_secure_token()
    hashed = hash_token(raw)
    return raw, hashed


def password_reset_expiry(minutes: int = 30) -> datetime:
    """Return a UTC datetime N minutes from now."""
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


# ── Legacy compat shim (old EmailService class calls) ─────────────────────────
# auth.py previously imported email_service.send_welcome / send_password_reset
# These thin wrappers keep that interface working without a class.

class _EmailServiceCompat:
    """Backward-compat shim — new code should call module functions directly."""

    def send_welcome(self, to_email: str, name: str) -> bool:
        return send_welcome_email(to_email, name)

    def send_password_reset(
        self,
        to_email: str,
        name: str,
        reset_token: str,
        expires_at: datetime,
    ) -> bool:
        _, _, _, frontend_url = _cfg()
        reset_url   = f"{frontend_url}/reset-password?token={reset_token}&email={to_email}"
        expires_str = expires_at.strftime("%d %b %Y at %H:%M")
        return send_reset_email(to_email, reset_url, expires_str)

    def send_verification_email(
        self,
        to_email: str,
        name: str,
        verification_token: str,
    ) -> bool:
        _, _, _, frontend_url = _cfg()
        verify_url = (
            f"{frontend_url}/verify-email?token={verification_token}&email={to_email}"
        )
        return send_verification_email(to_email, name, verify_url)


email_service = _EmailServiceCompat()
