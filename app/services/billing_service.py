"""
app/services/billing_service.py

Single source of truth for upgrading a user to Pro.

upgrade_user_to_pro() is the ONLY place in the codebase that sets
user.plan = "pro". All callers (verify endpoint, webhook handler)
must go through this function.

Rules enforced here:
  - Always updates both user and payment record in one transaction
  - Always rolls back on failure — no partial state
  - Idempotent: safe to call twice for the same reference
  - Sets current_period_end to now + 30 days
  - Records upgraded_at only on first upgrade
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.payment import Payment, PaymentStatus
from app.models.user import User

logger = logging.getLogger(__name__)


def upgrade_user_to_pro(
    user: User,
    db: Session,
    reference: str,
    paystack_data: dict | None = None,
) -> User:
    """
    Upgrade a user to Pro and update the associated payment record.

    Args:
        user:          The User ORM object to upgrade (already loaded in db session)
        db:            Active SQLAlchemy session
        reference:     Paystack transaction reference
        paystack_data: Full data dict from Paystack transaction response (optional)

    Returns:
        The refreshed User object after commit.

    Raises:
        Any exception after rolling back the session.
    """
    try:
        now = datetime.now(timezone.utc)

        # ── 1. Upgrade user ──────────────────────────────────────────────────
        user.plan                = "pro"
        user.subscription_status = "active"
        user.last_payment_date   = now
        user.current_period_end  = now + timedelta(days=30)

        # Record first-upgrade timestamp (never overwrite)
        if not getattr(user, "upgraded_at", None):
            user.upgraded_at = now

        # Store Paystack customer code if provided
        if paystack_data:
            customer = paystack_data.get("customer", {})
            if customer.get("customer_code"):
                user.paystack_customer_code = customer["customer_code"]

        # ── 2. Update payment record ─────────────────────────────────────────
        from sqlalchemy import select
        payment = db.execute(
            select(Payment).where(Payment.reference == reference)
        ).scalar_one_or_none()

        if payment:
            payment.status     = PaymentStatus.success
            payment.paid_at    = now
            payment.updated_at = now
            if paystack_data:
                payment.paystack_id = str(paystack_data.get("id", ""))
                payment.channel     = paystack_data.get("channel")
                payment.ip_address  = paystack_data.get("ip_address")
        else:
            logger.warning(
                "[billing_service] No payment record found for reference=%s — "
                "upgrade still applied to user", reference,
            )

        # ── 3. Commit everything atomically ──────────────────────────────────
        db.commit()
        db.refresh(user)

        logger.info(
            "[billing_service] upgraded user=%s (%s) to Pro | "
            "reference=%s | period_ends=%s",
            user.id, user.email, reference, user.current_period_end,
        )
        return user

    except Exception as exc:
        db.rollback()
        logger.error(
            "[billing_service] FAILED to upgrade user=%s | reference=%s | error=%s",
            user.id, reference, exc,
        )
        raise
