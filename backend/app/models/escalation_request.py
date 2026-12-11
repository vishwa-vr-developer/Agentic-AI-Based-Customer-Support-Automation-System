from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, Text, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import EscalationStatus, TicketPriority

if TYPE_CHECKING:
    from app.models.customer import Customer
    from app.models.support_ticket import SupportTicket
    from app.models.user import User


class EscalationRequest(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A case handed from the AI to a human support agent (also used for approvals)."""

    __tablename__ = "escalation_requests"

    customer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False
    )
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("support_tickets.id", ondelete="RESTRICT"), nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[TicketPriority] = mapped_column(
        str_enum(TicketPriority, "escalation_priority", 20),
        nullable=False,
        default=TicketPriority.MEDIUM,
        server_default=TicketPriority.MEDIUM.value,
    )
    escalation_status: Mapped[EscalationStatus] = mapped_column(
        str_enum(EscalationStatus, "escalation_status", 20),
        nullable=False,
        default=EscalationStatus.PENDING,
        server_default=EscalationStatus.PENDING.value,
    )
    assigned_support_agent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    resolution_notes: Mapped[str | None] = mapped_column(Text)
    # The LangGraph thread to resume (``conversations.id``).
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("conversations.id", ondelete="RESTRICT")
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(200), unique=True)
    requires_approval: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    context: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    # Who approved or rejected (``assigned_support_agent_id`` is who works on it).
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    customer: Mapped[Customer] = relationship(back_populates="escalation_requests")
    ticket: Mapped[SupportTicket] = relationship(back_populates="escalation_requests")
    assigned_support_agent: Mapped[User | None] = relationship(
        back_populates="assigned_escalations", foreign_keys=[assigned_support_agent_id]
    )

    __table_args__ = (
        CheckConstraint(
            "escalation_status NOT IN ('APPROVED', 'REJECTED', 'RESOLVED') OR resolved_at IS NOT NULL",
            name="closed_requires_timestamp",
        ),
        Index("ix_escalation_requests_status_priority", "escalation_status", "priority"),
        Index("ix_escalation_requests_customer_id", "customer_id"),
        Index("ix_escalation_requests_ticket_id", "ticket_id"),
        Index("ix_escalation_requests_assigned_agent", "assigned_support_agent_id"),
        Index("ix_escalation_requests_conversation_id", "conversation_id"),
    )

    def __repr__(self) -> str:
        return f"<EscalationRequest {self.id} {self.escalation_status}>"
