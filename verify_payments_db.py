#!/usr/bin/env python3
"""
verify_payments_db.py
Run: python verify_payments_db.py

Verifies all Pro users have correct DB state and detects mismatches.
"""
import sys
sys.path.insert(0, ".")

from app.core.database import SessionLocal
from app.models.user import User
from app.models.payment import Payment, PaymentStatus

db = SessionLocal()

print("\n── PRO USERS ──────────────────────────────────────────")
pro_users = db.query(User).filter(User.plan == "pro").all()
if not pro_users:
    print("  No Pro users yet")
else:
    for u in pro_users:
        print(f"  ✓ {u.email}")
        print(f"    Plan:          {u.plan}")
        print(f"    Status:        {u.subscription_status}")
        print(f"    Upgraded at:   {u.upgraded_at}")
        print(f"    Expires:       {u.current_period_end}")
        print(f"    Last payment:  {u.last_payment_date}")

print("\n── ALL PAYMENT RECORDS ────────────────────────────────")
payments = db.query(Payment).order_by(Payment.created_at.desc()).all()
if not payments:
    print("  No payment records yet")
else:
    for p in payments:
        user = db.query(User).filter(User.id == p.user_id).first()
        email = user.email if user else "unknown"
        symbol = "✓" if p.status == PaymentStatus.success else ("⏳" if p.status == PaymentStatus.pending else "✗")
        print(f"  {symbol} {email} | GHS {p.amount/100:.2f} | {p.status} | {p.reference[:24]}... | {p.created_at}")

print("\n── MISMATCH CHECK (paid users still on free plan) ─────")
success_refs = db.query(Payment).filter(Payment.status == PaymentStatus.success).all()
mismatches = []
for p in success_refs:
    user = db.query(User).filter(User.id == p.user_id).first()
    if user and user.plan != "pro":
        mismatches.append((user, p))

if not mismatches:
    print("  ✓ No mismatches — all paid users are on Pro")
else:
    print(f"  ✗ Found {len(mismatches)} mismatch(es) — auto-fixing:")
    for user, payment in mismatches:
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        user.plan                = "pro"
        user.subscription_status = "active"
        user.last_payment_date   = now
        user.current_period_end  = now + timedelta(days=30)
        if not user.upgraded_at:
            user.upgraded_at = now
        db.commit()
        print(f"    ✓ Fixed {user.email}")

print("\n───────────────────────────────────────────────────────\n")
db.close()
