from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, Text, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import RefundReason, RefundStatus

if TYPE_CHECKING:
    from app.models.order import Order
    from app.models.payment import Payment

# A refund in one of these states blocks a second request for the same order.
OPEN_REFUND_STATUSES = (
    RefundStatus.REQUESTED,
    RefundStatus.PENDING_APPROVAL,
    RefundStatus.APPROVED,
    RefundStatus.PROCESSING,
    RefundStatus.FAILED,
)
_OPEN_SQL = "status IN (" + ", ".join(f"'{s.value}'" for s in OPEN_REFUND_STATUSES) + ")"


class Refund(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A refund request and its approval state. It never moves money by itself."""

    __tablename__ = "refunds"

    refund_number: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("orders.id", ondelete="RESTRICT"), nullable=False
    )
    payment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("payments.id", ondelete="RESTRICT"), nullable=False
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    reason_code: Mapped[RefundReason] = mapped_column(
        str_enum(RefundReason, "refund_reason", 30), nullable=False
    )
    reason_text: Mapped[str | None] = mapped_column(Text)
    status: Mapped[RefundStatus] = mapped_column(
        str_enum(RefundStatus, "refund_status", 30),
        nullable=False,
        default=RefundStatus.REQUESTED,
        server_default=RefundStatus.REQUESTED.value,
    )
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("conversations.id", ondelete="RESTRICT")
    )
    escalation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("escalation_requests.id", ondelete="RESTRICT")
    )
    # Rule findings and policy source labels that supported the evaluation.
    evaluation: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    decision_notes: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_reference: Mapped[str | None] = mapped_column(String(100))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    order: Mapped[Order] = relationship(back_populates="refunds")
    payment: Mapped[Payment] = relationship()

    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("currency = upper(currency) AND char_length(currency) = 3", name="currency_iso"),
        CheckConstraint(
            "status <> 'COMPLETED' OR (provider_reference IS NOT NULL AND completed_at IS NOT NULL)",
            name="completed_requires_confirmation",
        ),
        Index("uq_refunds_one_open_per_order", "order_id", unique=True, postgresql_where=text(_OPEN_SQL)),
        Index("ix_refunds_order_id", "order_id"),
        Index("ix_refunds_payment_id", "payment_id"),
        Index("ix_refunds_customer_created", "customer_id", "created_at"),
        Index("ix_refunds_status", "status"),
        Index("ix_refunds_escalation_id", "escalation_id"),
        Index("ix_refunds_refund_number_upper", text("upper(refund_number)")),
    )

    def __repr__(self) -> str:
        return f"<Refund {self.refund_number} {self.status}>"
