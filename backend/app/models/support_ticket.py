from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import TicketPriority, TicketStatus

if TYPE_CHECKING:
    from app.models.customer import Customer
    from app.models.escalation_request import EscalationRequest
    from app.models.ticket_event import TicketEvent
    from app.models.user import User


class SupportTicket(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A formal support case, optionally assigned to a human support agent."""

    __tablename__ = "support_tickets"

    customer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False
    )
    ticket_number: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False)
    priority: Mapped[TicketPriority] = mapped_column(
        str_enum(TicketPriority, "ticket_priority", 20),
        nullable=False,
        default=TicketPriority.MEDIUM,
        server_default=TicketPriority.MEDIUM.value,
    )
    status: Mapped[TicketStatus] = mapped_column(
        str_enum(TicketStatus, "ticket_status", 30),
        nullable=False,
        default=TicketStatus.OPEN,
        server_default=TicketStatus.OPEN.value,
    )
    assigned_agent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    resolution_notes: Mapped[str | None] = mapped_column(Text)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    customer: Mapped[Customer] = relationship(back_populates="support_tickets")
    assigned_agent: Mapped[User | None] = relationship(
        back_populates="assigned_tickets", foreign_keys=[assigned_agent_id]
    )
    escalation_requests: Mapped[list[EscalationRequest]] = relationship(
        back_populates="ticket", passive_deletes="all"
    )
    events: Mapped[list[TicketEvent]] = relationship(
        back_populates="ticket", passive_deletes="all", order_by="TicketEvent.sequence"
    )

    __table_args__ = (
        CheckConstraint(
            "status NOT IN ('RESOLVED', 'CLOSED') OR resolved_at IS NOT NULL",
            name="resolved_requires_timestamp",
        ),
        Index("ix_support_tickets_customer_status", "customer_id", "status"),
        Index("ix_support_tickets_assigned_agent", "assigned_agent_id"),
        Index("ix_support_tickets_priority_status", "priority", "status"),
        Index("ix_support_tickets_number_upper", text("upper(ticket_number)")),
    )

    def __repr__(self) -> str:
        return f"<SupportTicket {self.ticket_number} {self.status}>"
