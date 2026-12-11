"""Support ticket lifecycle. Every change appends a ``ticket_events`` row.

Customers may open tickets, read their own, add messages and ask for escalation. Status,
priority, assignment and internal notes are restricted to staff (and the system).
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.authorization import Actor, customer_scope, verify_staff
from app.core.business_rules import TICKET_TRANSITIONS, BusinessRules
from app.core.exceptions import (
    AuthorizationError,
    InvalidInputError,
    InvalidTransitionError,
    RecordNotFoundError,
)
from app.core.redaction import redact
from app.models import (
    ActorType,
    SupportTicket,
    TicketEvent,
    TicketEventType,
    TicketPriority,
    TicketStatus,
    User,
    UserRole,
)
from app.repositories import audit_repository, customer_repository, ticket_repository

_DONE = (TicketStatus.RESOLVED, TicketStatus.CLOSED)
_RANK = list(TicketPriority)  # LOW < MEDIUM < HIGH < URGENT


def add_event(
    session: Session,
    ticket: SupportTicket,
    actor: Actor,
    event_type: TicketEventType,
    *,
    body: str | None = None,
    internal: bool = True,
    old: str | None = None,
    new: str | None = None,
) -> TicketEvent:
    event = TicketEvent(
        ticket_id=ticket.id,
        event_type=event_type,
        actor_type=actor.type,
        actor_user_id=actor.user_id,
        is_internal=internal,
        body=redact(body)[:4000] if body else None,
        old_value=old,
        new_value=new,
    )
    session.add(event)
    session.flush()
    return event


def get(session: Session, actor: Actor, *, ticket_id: uuid.UUID | None = None,
        ticket_number: str | None = None, for_update: bool = False) -> SupportTicket:
    ticket = ticket_repository.get(
        session, ticket_id=ticket_id, ticket_number=ticket_number,
        customer_id=customer_scope(session, actor), for_update=for_update,
    )
    if ticket is None:
        raise RecordNotFoundError("Ticket not found")
    return ticket


def _require_staff_or_system(session: Session, actor: Actor) -> None:
    if actor.type is not ActorType.SYSTEM:
        verify_staff(session, actor)


def create(
    session: Session,
    actor: Actor,
    rules: BusinessRules,
    *,
    customer_id: uuid.UUID,
    subject: str,
    description: str,
    category: str,
    priority: TicketPriority | None = None,
) -> SupportTicket:
    customer_scope(session, actor, customer_id)
    if customer_repository.get(session, customer_id) is None:
        raise RecordNotFoundError("Customer not found")
    subject, description = redact(subject.strip())[:255], redact(description.strip())[:4000]
    if not subject or not description:
        raise InvalidInputError("A ticket needs a subject and a description")
    # Customers do not choose their own priority.
    if priority is None or actor.type is ActorType.CUSTOMER:
        priority = rules.ticket_priority_for(category)
    ticket = SupportTicket(
        customer_id=customer_id,
        ticket_number=f"TCK-{datetime.now(UTC):%Y}-{secrets.token_hex(4).upper()}",
        subject=subject,
        description=description,
        category=category.upper()[:50],
        priority=priority,
        status=TicketStatus.OPEN,
    )
    session.add(ticket)
    session.flush()
    add_event(session, ticket, actor, TicketEventType.CREATED, internal=False, new=TicketStatus.OPEN.value)
    audit_repository.record(session, actor, "ticket.created", "ticket", ticket.id)
    return ticket


def _set_status(session: Session, actor: Actor, ticket: SupportTicket, status: TicketStatus,
                *, note: str | None = None) -> SupportTicket:
    previous = ticket.status
    if status not in TICKET_TRANSITIONS[previous]:
        raise InvalidTransitionError(f"A ticket cannot change from {previous} to {status}")
    ticket.status = status
    ticket.resolved_at = (ticket.resolved_at or datetime.now(UTC)) if status in _DONE else None
    if status in _DONE and note:
        ticket.resolution_notes = redact(note)[:2000]
    session.flush()
    add_event(session, ticket, actor, TicketEventType.STATUS_CHANGED, internal=False,
              old=previous.value, new=status.value)
    if note:
        add_event(session, ticket, actor, TicketEventType.INTERNAL_NOTE, body=note)
    audit_repository.record(session, actor, "ticket.status_changed", "ticket", ticket.id,
                            old=previous.value, new=status.value)
    return ticket


def change_status(session: Session, actor: Actor, ticket: SupportTicket, status: TicketStatus,
                  *, note: str | None = None) -> SupportTicket:
    _require_staff_or_system(session, actor)
    return _set_status(session, actor, ticket, status, note=note)


def change_priority(session: Session, actor: Actor, ticket: SupportTicket,
                    priority: TicketPriority) -> SupportTicket:
    _require_staff_or_system(session, actor)
    if ticket.status is TicketStatus.CLOSED:
        raise InvalidTransitionError("A closed ticket cannot be changed")
    previous = ticket.priority
    if previous is not priority:
        ticket.priority = priority
        session.flush()
        add_event(session, ticket, actor, TicketEventType.PRIORITY_CHANGED,
                  old=previous.value, new=priority.value)
        audit_repository.record(session, actor, "ticket.priority_changed", "ticket", ticket.id,
                                old=previous.value, new=priority.value)
    return ticket


def assign(session: Session, actor: Actor, ticket: SupportTicket,
           agent_id: uuid.UUID | None = None) -> SupportTicket:
    """Assign to ``agent_id``, or to the active support agent with the least open work."""
    _require_staff_or_system(session, actor)
    if ticket.status is TicketStatus.CLOSED:
        raise InvalidTransitionError("A closed ticket cannot be assigned")
    if agent_id is None:
        agent = customer_repository.least_loaded_support_agent(session)
        if agent is None:
            raise RecordNotFoundError("No active support agent is available")
    else:
        agent = session.get(User, agent_id)
        if agent is None or not agent.is_active or agent.role not in (UserRole.SUPPORT_AGENT, UserRole.ADMIN):
            raise InvalidInputError("Tickets can only be assigned to active support staff")
    previous = ticket.assigned_agent_id
    ticket.assigned_agent_id = agent.id
    session.flush()
    add_event(session, ticket, actor, TicketEventType.ASSIGNED,
              old=str(previous) if previous else None, new=str(agent.id))
    audit_repository.record(session, actor, "ticket.assigned", "ticket", ticket.id, agent_id=str(agent.id))
    return ticket


def add_internal_note(session: Session, actor: Actor, ticket: SupportTicket, body: str) -> TicketEvent:
    _require_staff_or_system(session, actor)
    if not body.strip():
        raise InvalidInputError("The note must not be empty")
    return add_event(session, ticket, actor, TicketEventType.INTERNAL_NOTE, body=body.strip())


def add_message(session: Session, actor: Actor, ticket: SupportTicket, body: str) -> TicketEvent:
    """A message the customer can see, written by the customer or by staff."""
    customer_scope(session, actor, ticket.customer_id)
    if actor.type not in (ActorType.CUSTOMER, ActorType.SUPPORT_AGENT, ActorType.ADMIN):
        raise AuthorizationError("Only the customer or support staff can write ticket messages")
    if not body.strip():
        raise InvalidInputError("The message must not be empty")
    if ticket.status is TicketStatus.CLOSED:
        raise InvalidTransitionError("This ticket is closed")
    from_customer = actor.type is ActorType.CUSTOMER
    event = add_event(
        session, ticket, actor,
        TicketEventType.CUSTOMER_MESSAGE if from_customer else TicketEventType.STAFF_REPLY,
        body=body.strip(), internal=False,
    )
    if from_customer and ticket.status is TicketStatus.WAITING_FOR_CUSTOMER:
        _set_status(session, Actor.system(), ticket, TicketStatus.IN_PROGRESS)
    return event


def mark_escalated(session: Session, actor: Actor, ticket: SupportTicket,
                   priority: TicketPriority) -> SupportTicket:
    """Status ``ESCALATED`` and at least ``priority``. Used by the escalation service."""
    if ticket.status is not TicketStatus.ESCALATED:
        _set_status(session, actor, ticket, TicketStatus.ESCALATED)
    if _RANK.index(priority) > _RANK.index(ticket.priority):
        change_priority(session, Actor.system(), ticket, priority)
    return ticket
