from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Boolean, CheckConstraint, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import UserRole

if TYPE_CHECKING:
    from app.models.customer import Customer
    from app.models.escalation_request import EscalationRequest
    from app.models.knowledge_document import KnowledgeDocument
    from app.models.support_ticket import SupportTicket


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Authentication identity for customers, support agents and admins.

    ``hashed_password`` only ever holds a password *hash* (hashing is implemented
    with JWT authentication in Phase 7); plain-text passwords are never stored.
    """

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        str_enum(UserRole, "user_role", 20),
        nullable=False,
        default=UserRole.CUSTOMER,
        server_default=UserRole.CUSTOMER.value,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    is_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    customer: Mapped[Customer | None] = relationship(
        back_populates="user", uselist=False, lazy="joined"
    )
    assigned_tickets: Mapped[list[SupportTicket]] = relationship(
        back_populates="assigned_agent",
        foreign_keys="SupportTicket.assigned_agent_id",
        passive_deletes=True,
    )
    assigned_escalations: Mapped[list[EscalationRequest]] = relationship(
        back_populates="assigned_support_agent",
        foreign_keys="EscalationRequest.assigned_support_agent_id",
        passive_deletes=True,
    )
    uploaded_documents: Mapped[list[KnowledgeDocument]] = relationship(
        back_populates="uploader", passive_deletes="all"
    )

    __table_args__ = (
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        CheckConstraint("position('@' in email) > 1", name="email_has_at"),
        Index("ix_users_role", "role"),
    )

    def __repr__(self) -> str:
        return f"<User {self.email} role={self.role}>"
