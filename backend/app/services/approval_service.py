"""Escalations to human staff and human approval decisions.

``escalation_requests`` is the approval record: it keeps the context, the conversation to
resume, and who decided what, when and why. An open request is never an approval.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.authorization import Actor, customer_scope, verify_staff
from app.core.business_rules import BusinessRules
from app.core.exceptions import InvalidTransitionError, RecordNotFoundError
from app.core.redaction import redact
from app.models import (
    EscalationRequest,
    EscalationStatus,
    RefundStatus,
    SupportTicket,
    TicketEventType,
    TicketPriority,
    TicketStatus,
    UserRole,
)
from app.repositories import (
    audit_repository,
    conversation_repository,
    refund_repository,
    ticket_repository,
)
from app.services import refund_service, ticket_service

logger = logging.getLogger(__name__)

_DECIDED = (EscalationStatus.APPROVED, EscalationStatus.REJECTED)


class CaseRequest(BaseModel):
    """What the escalation step hands over to staff."""

    customer_id: uuid.UUID
    idempotency_key: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=2000)
    priority: TicketPriority
    category: str = "OTHER"
    customer_message: str = Field(min_length=1)
    summary: str = ""
    requires_approval: bool = False
    conversation_id: uuid.UUID | None = None
    refund_numbers: list[str] = Field(default_factory=list)
    context: dict[str, Any] = Field(default_factory=dict)


def _link_refunds(session: Session, escalation: EscalationRequest, numbers: list[str]) -> None:
    for number in numbers:
        refund = refund_repository.get(session, refund_number=number, customer_id=escalation.customer_id)
        if refund and refund.escalation_id is None and refund.status is RefundStatus.PENDING_APPROVAL:
            refund.escalation_id = escalation.id
    session.flush()


def open_case(
    session: Session, request: CaseRequest, rules: BusinessRules
) -> tuple[EscalationRequest, SupportTicket]:
    """Create the ticket and escalation request. Idempotent per ``idempotency_key``.

    A conversation that already has an open, non-approval escalation gets a note on that
    ticket instead of a second ticket.
    """
    actor = Actor.system()
    existing = ticket_repository.escalation_by_key(session, request.idempotency_key)
    if existing is not None:
        customer_scope(session, Actor.customer(request.customer_id), existing.customer_id)
        _link_refunds(session, existing, request.refund_numbers)
        return existing, existing.ticket

    conversation_id = request.conversation_id
    conversation = conversation_repository.get(session, conversation_id) if conversation_id else None
    if conversation is None or conversation.customer_id != request.customer_id:
        conversation_id = None

    if conversation_id and not request.requires_approval:
        open_one = ticket_repository.open_escalation_for_conversation(
            session, conversation_id, request.customer_id
        )
        if open_one is not None and not open_one.requires_approval:
            ticket_service.add_event(
                session, open_one.ticket, actor, TicketEventType.INTERNAL_NOTE,
                body=f"Escalated again: {request.reason}. Latest message: {request.customer_message}",
            )
            return open_one, open_one.ticket

    ticket = ticket_service.create(
        session, actor, rules,
        customer_id=request.customer_id,
        subject=f"{request.category.title()} support request",
        description=request.customer_message,
        category=request.category,
        priority=request.priority,
    )
    ticket_service.mark_escalated(session, actor, ticket, request.priority)
    escalation = EscalationRequest(
        customer_id=request.customer_id,
        ticket_id=ticket.id,
        reason=redact(request.reason),
        priority=request.priority,
        escalation_status=EscalationStatus.PENDING,
        conversation_id=conversation_id,
        idempotency_key=request.idempotency_key,
        requires_approval=request.requires_approval,
        context=request.context,
    )
    session.add(escalation)
    session.flush()
    ticket_service.add_event(session, ticket, actor, TicketEventType.ESCALATED, body=request.reason)
    if request.summary:
        ticket_service.add_event(
            session, ticket, actor, TicketEventType.INTERNAL_NOTE, body=request.summary
        )
    _link_refunds(session, escalation, request.refund_numbers)
    audit_repository.record(
        session, actor, "escalation.opened", "escalation", escalation.id,
        requires_approval=request.requires_approval, priority=request.priority.value,
    )
    return escalation, ticket


def expires_at(escalation: EscalationRequest, expiry_hours: int) -> datetime | None:
    if not escalation.requires_approval or not expiry_hours:
        return None
    return escalation.created_at + timedelta(hours=expiry_hours)


def record_decision(
    session: Session, escalation_id: uuid.UUID, reviewer_id: uuid.UUID, *, approved: bool, notes: str = "",
    expiry_hours: int = 0,
) -> EscalationRequest:
    """Record a human approval or rejection and apply it to the linked refunds.

    The reviewer's identity and role are checked against the database. Submitting the same
    decision again is a no-op; a different decision is refused.
    """
    escalation = ticket_repository.get_escalation(session, escalation_id, for_update=True)
    if escalation is None:
        raise RecordNotFoundError("Approval request not found")
    reviewer = verify_staff(session, Actor.staff(reviewer_id, UserRole.SUPPORT_AGENT))
    actor = Actor.staff(reviewer.id, reviewer.role)
    if not escalation.requires_approval:
        raise InvalidTransitionError("This escalation does not ask for an approval")
    wanted = EscalationStatus.APPROVED if approved else EscalationStatus.REJECTED
    if escalation.escalation_status is wanted:
        return escalation
    if escalation.escalation_status in (*_DECIDED, EscalationStatus.RESOLVED):
        raise InvalidTransitionError("This request has already been decided")

    now = datetime.now(UTC)
    deadline = expires_at(escalation, expiry_hours)
    if approved and deadline is not None and now > deadline:
        raise InvalidTransitionError("This approval request has expired and can only be rejected")
    escalation.escalation_status = wanted
    escalation.resolved_at = now
    escalation.decided_by_id = reviewer.id
    escalation.resolution_notes = redact(notes) or None
    session.flush()

    for refund in refund_repository.for_escalation(session, escalation.id):
        if refund.status is RefundStatus.PENDING_APPROVAL:
            refund_service.transition(
                session, actor, refund,
                RefundStatus.APPROVED if approved else RefundStatus.REJECTED, notes=notes or None,
            )

    ticket = escalation.ticket
    ticket_service.add_event(
        session, ticket, actor, TicketEventType.DECISION, body=notes or None, new=wanted.value
    )
    # Approval leaves work to do (no money has moved); rejection settles the ticket.
    target = TicketStatus.IN_PROGRESS if approved else TicketStatus.RESOLVED
    if ticket.status not in (target, TicketStatus.RESOLVED, TicketStatus.CLOSED):
        ticket_service.change_status(session, actor, ticket, target)
    audit_repository.record(
        session, actor, "escalation.decided", "escalation", escalation.id, outcome=wanted.value
    )
    logger.info("escalation=%s decision=%s", escalation.id, wanted)
    return escalation


def escalate_ticket(
    session: Session, actor: Actor, ticket: SupportTicket, reason: str, priority: TicketPriority
) -> EscalationRequest:
    """Hand an existing ticket to a human. The caller has checked ownership."""
    ticket_service.mark_escalated(session, actor, ticket, priority)
    escalation = EscalationRequest(
        customer_id=ticket.customer_id,
        ticket_id=ticket.id,
        reason=redact(reason),
        priority=priority,
        escalation_status=EscalationStatus.PENDING,
    )
    session.add(escalation)
    session.flush()
    ticket_service.add_event(session, ticket, actor, TicketEventType.ESCALATED, body=reason)
    audit_repository.record(
        session, actor, "escalation.opened", "escalation", escalation.id,
        requires_approval=False, priority=priority.value,
    )
    return escalation
