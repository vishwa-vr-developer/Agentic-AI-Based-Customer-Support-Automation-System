from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, Text, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import ExecutionStatus

if TYPE_CHECKING:
    from app.models.conversation import Conversation


class AgentExecutionLog(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Audit record of one agent step. Store summaries only, never full PII payloads."""

    __tablename__ = "agent_execution_logs"

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("conversations.id", ondelete="RESTRICT"), nullable=False
    )
    agent_name: Mapped[str] = mapped_column(String(100), nullable=False)
    input_summary: Mapped[str | None] = mapped_column(Text)
    output_summary: Mapped[str | None] = mapped_column(Text)
    execution_status: Mapped[ExecutionStatus] = mapped_column(
        str_enum(ExecutionStatus, "execution_status", 20), nullable=False
    )
    execution_time_ms: Mapped[int | None] = mapped_column(Integer)
    error_message: Mapped[str | None] = mapped_column(Text)
    # See Message.meta: attribute ``meta`` maps to the ``metadata`` column.
    meta: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    conversation: Mapped[Conversation] = relationship(back_populates="execution_logs")

    __table_args__ = (
        CheckConstraint("execution_time_ms >= 0", name="execution_time_non_negative"),
        Index("ix_agent_execution_logs_conversation_created", "conversation_id", "created_at"),
        Index("ix_agent_execution_logs_agent_status", "agent_name", "execution_status"),
    )

    def __repr__(self) -> str:
        return f"<AgentExecutionLog {self.agent_name} {self.execution_status}>"
