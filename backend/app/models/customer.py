from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.conversation import Conversation
    from app.models.escalation_request import EscalationRequest
    from app.models.order import Order
    from app.models.support_ticket import SupportTicket
    from app.models.user import User


class Customer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Customer profile; exactly one per customer-role user."""

    __tablename__ = "customers"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), unique=True, nullable=False
    )
    phone: Mapped[str | None] = mapped_column(String(30))
    address: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(100))
    state: Mapped[str | None] = mapped_column(String(100))
    postal_code: Mapped[str | None] = mapped_column(String(20))
    country: Mapped[str | None] = mapped_column(String(100))

    user: Mapped[User] = relationship(back_populates="customer")
    orders: Mapped[list[Order]] = relationship(
        back_populates="customer", passive_deletes="all", order_by="Order.ordered_at.desc()"
    )
    support_tickets: Mapped[list[SupportTicket]] = relationship(
        back_populates="customer", passive_deletes="all", order_by="SupportTicket.created_at.desc()"
    )
    conversations: Mapped[list[Conversation]] = relationship(
        back_populates="customer", passive_deletes="all", order_by="Conversation.created_at.desc()"
    )
    escalation_requests: Mapped[list[EscalationRequest]] = relationship(
        back_populates="customer", passive_deletes="all"
    )

    def __repr__(self) -> str:
        return f"<Customer {self.id}>"
