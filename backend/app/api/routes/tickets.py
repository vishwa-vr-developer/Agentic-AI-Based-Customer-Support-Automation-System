from __future__ import annotations

import uuid

from fastapi import APIRouter

from app.api.dependencies import (
    ContainerDep,
    CurrentUser,
    NewestFirst,
    Principal,
    RecordRef,
    StaffUser,
    lookup_key,
    rate_limit,
)
from app.api.errors import ApiError
from app.core.exceptions import AuthorizationError
from app.models import TicketPriority, TicketStatus
from app.schemas.api import (
    Envelope,
    EscalationOut,
    Page,
    TicketCreate,
    TicketDetailOut,
    TicketEscalate,
    TicketMessageCreate,
    TicketOut,
    TicketPatch,
    ok,
)

router = APIRouter(prefix="/tickets", tags=["Tickets"])


def _number(container: ContainerDep, principal: Principal, ref: str) -> str:
    """Resolve UUID or number, applying the ownership check."""
    key = lookup_key(ref, "ticket_id", "ticket_number")
    return container.tools.tickets.find(principal.actor, **key).unwrap()["ticket_number"]


@router.post("", response_model=Envelope[TicketOut], status_code=201, summary="Open a ticket",
             response_model_exclude_unset=True, dependencies=[rate_limit("write")])
def create_ticket(body: TicketCreate, container: ContainerDep, principal: CurrentUser):
    """Customers open tickets for themselves. Staff must name the customer."""
    actor = principal.actor
    if principal.is_staff:
        if body.customer_id is None:
            raise ApiError(422, "VALIDATION_ERROR", "customer_id is required for staff")
    elif body.customer_id is not None:
        raise AuthorizationError("customer_id is taken from your sign-in; do not send it")
    result = container.tools.tickets.create_ticket(
        actor, customer_id=body.customer_id or actor.customer_id, subject=body.subject,
        description=body.description, category=body.category, priority=body.priority,
    )
    return ok(result.unwrap(), "Ticket created")


@router.get("", response_model=Envelope[Page[TicketOut]], summary="List tickets",
            response_model_exclude_unset=True)
def list_tickets(
    container: ContainerDep,
    principal: CurrentUser,
    paging: NewestFirst,
    status: TicketStatus | None = None,
    customer_id: uuid.UUID | None = None,
):
    result = container.tools.tickets.page(
        principal.actor, status=status, customer_id=customer_id, **paging.as_kwargs()
    )
    return ok(result.unwrap())


@router.get("/{ticket_id}", response_model=Envelope[TicketDetailOut], summary="A ticket and its history",
            response_model_exclude_unset=True)
def get_ticket(ticket_id: RecordRef, container: ContainerDep, principal: CurrentUser):
    """Customers see only customer-visible entries; internal notes are staff only."""
    number = _number(container, principal, ticket_id)
    return ok(container.tools.tickets.get_history(principal.actor, number).unwrap())


@router.patch("/{ticket_id}", response_model=Envelope[TicketOut], summary="Update (staff)",
              response_model_exclude_unset=True, dependencies=[rate_limit("write")])
def update_ticket(ticket_id: RecordRef, body: TicketPatch, container: ContainerDep, principal: StaffUser):
    """Status, priority, assignment and an internal note, applied together or not at all."""
    number = _number(container, principal, ticket_id)
    result = container.tools.tickets.update(principal.actor, number, **body.model_dump(exclude_none=True))
    return ok(result.unwrap(), "Ticket updated")


@router.post("/{ticket_id}/messages", response_model=Envelope[TicketDetailOut], status_code=201,
             summary="Add a message or internal note", response_model_exclude_unset=True,
             dependencies=[rate_limit("write")])
def add_message(
    ticket_id: RecordRef, body: TicketMessageCreate, container: ContainerDep, principal: CurrentUser
):
    actor, tickets = principal.actor, container.tools.tickets
    number = _number(container, principal, ticket_id)
    add = tickets.add_internal_note if body.internal else tickets.add_message
    add(actor, number, body.body).unwrap()
    return ok(tickets.get_history(actor, number).unwrap(), "Added")


@router.post("/{ticket_id}/escalate", response_model=Envelope[EscalationOut], summary="Escalate",
             response_model_exclude_unset=True, dependencies=[rate_limit("write")])
def escalate_ticket(
    ticket_id: RecordRef, body: TicketEscalate, container: ContainerDep, principal: CurrentUser
):
    """Escalating an already escalated ticket returns the open escalation."""
    number = _number(container, principal, ticket_id)
    priority = (body.priority if principal.is_staff else None) or TicketPriority.HIGH
    result = container.tools.tickets.escalate(principal.actor, number, body.reason, priority)
    return ok(result.unwrap(), "Escalated to our support team")
