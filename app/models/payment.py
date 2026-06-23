"""
app/models/payment.py

Payment history — every Paystack transaction attempt is recorded here.

Rules enforced by this model:
  - reference is UNIQUE — no duplicate payment records
  - amount is stored in pesewas (integer), divided by 100 for display in GHS
  - status covers the full Paystack lifecycle: pending → success / failed / abandoned
"""
from __future__ import annotations

import enum
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def _uuid() -> str:
    return str(uuid4())


class PaymentStatus(str, enum.Enum):
    pending   = "pending"
    success   = "success"
    failed    = "failed"
    abandoned = "abandoned"


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)

    # Owner
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )

    # Paystack transaction identity
    reference:   Mapped[str]           = mapped_column(String(255), unique=True, nullable=False, index=True)
    paystack_id: Mapped[str | None]    = mapped_column(String(255), nullable=True)

    # Amount — always stored in pesewas (5000 = GHS 50)
    amount:   Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(10), default="GHS")

    # Status lifecycle
    status: Mapped[PaymentStatus] = mapped_column(
        Enum(PaymentStatus), nullable=False, default=PaymentStatus.pending
    )

    # Plan purchased
    plan: Mapped[str] = mapped_column(String(50), default="pro")

    # Paystack response details
    channel:    Mapped[str | None] = mapped_column(String(50),  nullable=True)  # card, mobile_money, bank
    ip_address: Mapped[str | None] = mapped_column(String(64),  nullable=True)

    # Timestamps
    paid_at:    Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime]        = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime]        = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationship
    user = relationship("User", back_populates="payments")
