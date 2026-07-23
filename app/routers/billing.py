"""
app/routers/billing.py

POST /api/billing/initialize      — create Paystack transaction, record pending payment
GET  /api/billing/verify/{ref}    — verify payment, upgrade user via billing_service
POST /api/billing/webhook         — unauthenticated Paystack webhook (HMAC verified)
GET  /api/billing/status          — current plan + subscription info
GET  /api/billing/history         — payment history for the authenticated user

All upgrades go through billing_service.upgrade_user_to_pro().
"""
from __future__ import annotations

import hashlib
import hmac
import json as _json
import logging
from datetime import datetime, timezone

import requests as http_requests
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.payment import Payment, PaymentStatus
from app.models.user import User
from app.services.billing_service import upgrade_user_to_pro

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/billing", tags=["Billing"])


# ── helpers ────────────────────────────────────────────────────────────────────

def _paystack_headers() -> dict:
    settings = get_settings()
    if not settings.PAYSTACK_SECRET_KEY:
        raise HTTPException(
            status_code=503,
            detail="Paystack is not configured. Set PAYSTACK_SECRET_KEY in the environment.",
        )
    return {
        "Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}",
        "Content-Type":  "application/json",
    }


def _user_response(user: User) -> dict:
    """Consistent user dict for billing responses."""
    return {
        "id":                  str(user.id),
        "plan":                user.plan,
        "subscription_status": user.subscription_status,
        "current_period_end":  (
            user.current_period_end.isoformat()
            if user.current_period_end else None
        ),
        "last_payment_date": (
            user.last_payment_date.isoformat()
            if user.last_payment_date else None
        ),
    }


# ── POST /billing/initialize ───────────────────────────────────────────────────

@router.post("/initialize")
async def initialize_payment(
    plan_data: dict,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Initialise a Paystack transaction.
    Records a pending Payment row immediately so every attempt is tracked.
    Returns { authorization_url, reference }.
    """
    if plan_data.get("plan") != "pro":
        raise HTTPException(status_code=400, detail="Invalid plan. Only 'pro' is supported.")

    settings = get_settings()
    amount   = 1500  # GHS 15 in pesewas

    try:
        response = http_requests.post(
            "https://api.paystack.co/transaction/initialize",
            headers=_paystack_headers(),
            json={
                "email":        current_user.email,
                "amount":       amount,
                "currency":     "GHS",
                "callback_url": f"{settings.FRONTEND_URL}/billing/success",
                "metadata": {
                    "user_id": str(current_user.id),
                    "plan":    "pro",
                },
            },
            timeout=15,
        )
    except Exception as exc:
        logger.exception("Paystack initialize request failed")
        raise HTTPException(status_code=502, detail=f"Payment gateway error: {exc}")

    data = response.json()
    if not data.get("status"):
        raise HTTPException(status_code=400, detail=data.get("message", "Paystack error"))

    reference = data["data"]["reference"]

    # Record pending payment — only if not already stored
    existing = db.execute(
        select(Payment).where(Payment.reference == reference)
    ).scalar_one_or_none()

    if not existing:
        db.add(Payment(
            user_id   = str(current_user.id),
            reference = reference,
            amount    = amount,
            currency  = "GHS",
            status    = PaymentStatus.pending,
            plan      = "pro",
        ))
        db.commit()
        logger.info("[billing] created pending payment reference=%s user=%s", reference, current_user.id)

    return {
        "authorization_url": data["data"]["authorization_url"],
        "reference":         reference,
    }


# ── GET /billing/verify/{reference} ───────────────────────────────────────────

@router.get("/verify/{reference}")
async def verify_payment(
    reference: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Verify a Paystack transaction after the user returns from checkout.
    Idempotent — safe to call multiple times for the same reference.
    Uses billing_service.upgrade_user_to_pro() as the single upgrade path.
    """
    # ── Idempotency check: already verified? ─────────────────────────────────
    already = db.execute(
        select(Payment).where(
            Payment.reference == reference,
            Payment.status    == PaymentStatus.success,
        )
    ).scalar_one_or_none()

    if already:
        logger.info("[billing] reference=%s already verified — returning current state", reference)
        db.refresh(current_user)  # always return fresh DB state
        return {
            "success":          True,
            "plan":             current_user.plan,
            "already_verified": True,
            "user":             _user_response(current_user),
        }

    # ── Verify with Paystack ──────────────────────────────────────────────────
    try:
        response = http_requests.get(
            f"https://api.paystack.co/transaction/verify/{reference}",
            headers=_paystack_headers(),
            timeout=15,
        )
    except Exception as exc:
        logger.exception("Paystack verify request failed")
        raise HTTPException(status_code=502, detail=f"Payment gateway error: {exc}")

    data = response.json()

    if not data.get("status") or data["data"]["status"] != "success":
        # Mark payment as failed
        failed_payment = db.execute(
            select(Payment).where(Payment.reference == reference)
        ).scalar_one_or_none()
        if failed_payment:
            failed_payment.status     = PaymentStatus.failed
            failed_payment.updated_at = datetime.now(timezone.utc)
            db.commit()
        raise HTTPException(status_code=400, detail="Payment verification failed")

    tx = data["data"]

    # Verify amount
    if tx.get("amount", 0) < 1500:
        raise HTTPException(status_code=400, detail="Payment amount mismatch")

    # Verify user matches metadata
    metadata = tx.get("metadata", {})
    if str(metadata.get("user_id")) != str(current_user.id):
        raise HTTPException(status_code=403, detail="User mismatch")

    # ── Single upgrade path ───────────────────────────────────────────────────
    updated_user = upgrade_user_to_pro(
        user=current_user,
        db=db,
        reference=reference,
        paystack_data=tx,
    )

    return {
        "success": True,
        "plan":    updated_user.plan,
        "user":    _user_response(updated_user),
    }


# ── GET /billing/status ────────────────────────────────────────────────────────

@router.get("/status")
async def billing_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return current plan and subscription info, always fresh from DB."""
    db.refresh(current_user)
    return _user_response(current_user)


# ── GET /billing/history ───────────────────────────────────────────────────────

@router.get("/history")
async def get_billing_history(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return all payment records for the current user, newest first."""
    payments = (
        db.execute(
            select(Payment)
            .where(Payment.user_id == str(current_user.id))
            .order_by(Payment.created_at.desc())
        )
        .scalars()
        .all()
    )
    return [
        {
            "id":         p.id,
            "reference":  p.reference,
            "amount":     p.amount / 100,   # pesewas → GHS
            "currency":   p.currency,
            "status":     p.status,
            "plan":       p.plan,
            "channel":    p.channel,
            "paid_at":    p.paid_at.isoformat()    if p.paid_at    else None,
            "created_at": p.created_at.isoformat() if p.created_at else None,
        }
        for p in payments
    ]


# ── POST /billing/webhook ─────────────────────────────────────────────────────
# Unauthenticated — Paystack calls this directly.
# Security via HMAC-SHA512 signature verification.

@router.post("/webhook", status_code=200)
async def paystack_webhook(
    request: Request,
    db: Session = Depends(get_db),
):
    settings   = get_settings()
    body_bytes = await request.body()

    # Signature verification
    if settings.PAYSTACK_SECRET_KEY:
        sig_header = request.headers.get("x-paystack-signature", "")
        expected   = hmac.new(
            settings.PAYSTACK_SECRET_KEY.encode(),
            body_bytes,
            hashlib.sha512,
        ).hexdigest()
        if not hmac.compare_digest(expected, sig_header):
            logger.warning("[webhook] invalid Paystack signature — ignoring")
            raise HTTPException(status_code=400, detail="Invalid signature")

    try:
        payload = _json.loads(body_bytes)
    except Exception:
        payload = {}

    event = payload.get("event", "")
    data  = payload.get("data", {})
    logger.info("[webhook] received event=%s", event)

    # ── charge.success ────────────────────────────────────────────────────────
    if event == "charge.success":
        metadata  = data.get("metadata", {})
        user_id   = metadata.get("user_id")
        reference = data.get("reference")

        if user_id and reference:
            # Idempotency: only process if not already upgraded
            already = db.execute(
                select(Payment).where(
                    Payment.reference == reference,
                    Payment.status    == PaymentStatus.success,
                )
            ).scalar_one_or_none()

            if already:
                logger.info("[webhook] reference=%s already processed — skipping", reference)
            else:
                user = db.execute(
                    select(User).where(User.id == user_id)
                ).scalar_one_or_none()

                if user:
                    upgrade_user_to_pro(
                        user=user,
                        db=db,
                        reference=reference,
                        paystack_data=data,
                    )
                    logger.info("[webhook] charge.success — upgraded user=%s", user_id)

    # ── subscription.create ───────────────────────────────────────────────────
    elif event == "subscription.create":
        customer_code = data.get("customer", {}).get("customer_code")
        if customer_code:
            user = db.execute(
                select(User).where(User.paystack_customer_code == customer_code)
            ).scalar_one_or_none()
            if user:
                user.paystack_subscription_code = data.get("subscription_code")
                user.subscription_status        = "active"
                db.commit()
                logger.info("[webhook] subscription.create customer=%s", customer_code)

    # ── subscription.disable ─────────────────────────────────────────────────
    elif event == "subscription.disable":
        customer_code = data.get("customer", {}).get("customer_code")
        if customer_code:
            user = db.execute(
                select(User).where(User.paystack_customer_code == customer_code)
            ).scalar_one_or_none()
            if user:
                user.subscription_status = "cancelled"
                user.plan                = "free"
                db.commit()
                logger.info("[webhook] subscription.disable — downgraded customer=%s", customer_code)

    # ── invoice.payment_failed ────────────────────────────────────────────────
    elif event == "invoice.payment_failed":
        customer_code = data.get("customer", {}).get("customer_code")
        if customer_code:
            user = db.execute(
                select(User).where(User.paystack_customer_code == customer_code)
            ).scalar_one_or_none()
            if user:
                user.subscription_status = "past_due"
                db.commit()
                logger.info("[webhook] invoice.payment_failed customer=%s", customer_code)

    return {"status": "ok"}
