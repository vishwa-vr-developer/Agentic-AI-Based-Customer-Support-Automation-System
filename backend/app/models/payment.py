from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.core.redaction import redact
from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import PaymentStatus

if TYPE_CHECKING:
    from app.models.order import Order


class Payment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Payment transaction record.

    SECURITY: only a gateway reference and the payment *method label* are stored.
    Card numbers, CVVs, bank credentials and similar data must never be persisted.
    """

    __tablename__ = "payments"

    order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("orders.id", ondelete="RESTRICT"), nullable=False
    )
    payment_reference: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    payment_method: Mapped[str] = mapped_column(String(50), nullable=False)
    payment_status: Mapped[PaymentStatus] = mapped_column(
        str_enum(PaymentStatus, "payment_status", 30),
        nullable=False,
        default=PaymentStatus.PENDING,
        server_default=PaymentStatus.PENDING.value,
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="USD", server_default="USD"
    )
    transaction_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    order: Mapped[Order] = relationship(back_populates="payments")

    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("currency = upper(currency) AND char_length(currency) = 3", name="currency_iso"),
        Index("ix_payments_order_id", "order_id"),
        Index("ix_payments_status", "payment_status"),
        Index("ix_payments_reference_upper", text("upper(payment_reference)")),
    )

    @validates("payment_method", "payment_reference")
    def _refuse_card_data(self, key: str, value: str) -> str:
        if value and redact(value) != value:
            raise ValueError(f"{key} must not contain card numbers or secrets")
        return value

    def __repr__(self) -> str:
        return f"<Payment {self.payment_reference} {self.payment_status}>"
