from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import ConversationStatus

if TYPE_CHECKING:
    from app.models.agent_execution_log import AgentExecutionLog
    from app.models.customer import Customer
    from app.models.message import Message


class Conversation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A customer chat session. ``id`` doubles as the LangGraph ``thread_id`` (Phase 4)."""

    __tablename__ = "conversations"

    customer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False
    )
    conversation_title: Mapped[str | None] = mapped_column(String(255))
    conversation_status: Mapped[ConversationStatus] = mapped_column(
        str_enum(ConversationStatus, "conversation_status", 20),
        nullable=False,
        default=ConversationStatus.ACTIVE,
        server_default=ConversationStatus.ACTIVE.value,
    )

    # Soft delete (Phase 7): hidden from the customer, kept for audit and staff.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    customer: Mapped[Customer] = relationship(back_populates="conversations")
    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation", passive_deletes="all", order_by="Message.created_at"
    )
    execution_logs: Mapped[list[AgentExecutionLog]] = relationship(
        back_populates="conversation", passive_deletes="all", order_by="AgentExecutionLog.created_at"
    )

    __table_args__ = (
        Index("ix_conversations_customer_status", "customer_id", "conversation_status"),
    )

    def __repr__(self) -> str:
        return f"<Conversation {self.id} {self.conversation_status}>"
