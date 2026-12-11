from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.models import Customer, SupportTicket, TicketStatus, User, UserRole


def get(session: Session, customer_id: uuid.UUID) -> Customer | None:
    return session.scalar(
        select(Customer).options(joinedload(Customer.user)).where(Customer.id == customer_id)
    )


def get_by_email(session: Session, email: str) -> Customer | None:
    return session.scalar(
        select(Customer)
        .join(User, Customer.user_id == User.id)
        .options(joinedload(Customer.user))
        .where(User.email == email.strip().lower())
    )


def least_loaded_support_agent(session: Session) -> User | None:
    """Active support agent with the fewest unfinished tickets."""
    open_tickets = (
        select(func.count(SupportTicket.id))
        .where(
            SupportTicket.assigned_agent_id == User.id,
            SupportTicket.status.not_in((TicketStatus.RESOLVED, TicketStatus.CLOSED)),
        )
        .correlate(User)
        .scalar_subquery()
    )
    return session.scalars(
        select(User)
        .where(User.role == UserRole.SUPPORT_AGENT, User.is_active.is_(True))
        .order_by(open_tickets, User.created_at, User.id)
        .limit(1)
    ).unique().first()
