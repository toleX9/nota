from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import uuid4

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def _uuid_str() -> str:
    return str(uuid4())


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    university: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    role: Mapped[str] = mapped_column(String(50), default="student")

    # Plan: "free" | "pro"
    plan: Mapped[str] = mapped_column(String(20), nullable=False, default="free")

    # ── Billing / Paystack ────────────────────────────────────────────────────
    subscription_status:        Mapped[Optional[str]] = mapped_column(String(50),   nullable=True)
    paystack_customer_code:     Mapped[Optional[str]] = mapped_column(String(255),  nullable=True)
    paystack_subscription_code: Mapped[Optional[str]] = mapped_column(String(255),  nullable=True)
    paystack_email_token:       Mapped[Optional[str]] = mapped_column(String(255),  nullable=True)
    last_payment_date:          Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    current_period_end:         Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    upgraded_at:                Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # ── Cloudinary avatar ─────────────────────────────────────────────────────
    # Always store both fields; derive display URL via avatar_url() helper.
    avatar_public_id: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    avatar_url:       Mapped[Optional[str]] = mapped_column(String(2048), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    payments = relationship("Payment", back_populates="user", cascade="all, delete-orphan")