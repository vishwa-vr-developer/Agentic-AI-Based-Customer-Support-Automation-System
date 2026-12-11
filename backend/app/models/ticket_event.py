from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, CheckConstraint, ForeignKey, Identity, Index, String, Text, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import ActorType, TicketEventType

if TYPE_CHECKING:
    from app.models.support_ticket import SupportTicket


class TicketEvent(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only ticket history: changes, notes and messages, with who did what."""

    __tablename__ = "ticket_events"

    # Insertion order. ``created_at`` is identical for events of one transaction.
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(), nullable=False)
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("support_tickets.id", ondelete="RESTRICT"), nullable=False
    )
    event_type: Mapped[TicketEventType] = mapped_column(
        str_enum(TicketEventType, "ticket_event_type", 30), nullable=False
    )
    actor_type: Mapped[ActorType] = mapped_column(str_enum(ActorType, "ticket_event_actor", 20), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    is_internal: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    body: Mapped[str | None] = mapped_column(Text)
    old_value: Mapped[str | None] = mapped_column(String(100))
    new_value: Mapped[str | None] = mapped_column(String(100))

    ticket: Mapped[SupportTicket] = relationship(back_populates="events")

    __table_args__ = (
        CheckConstraint("event_type <> 'INTERNAL_NOTE' OR is_internal", name="notes_are_internal"),
        Index("ix_ticket_events_ticket_sequence", "ticket_id", "sequence"),
    )

    def __repr__(self) -> str:
        return f"<TicketEvent {self.event_type} on {self.ticket_id}>"
