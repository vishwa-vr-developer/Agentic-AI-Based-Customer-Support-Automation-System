"""Support tickets, their history and escalation/approval requests."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import (
    EscalationRequest,
    EscalationStatus,
    SupportTicket,
    TicketEvent,
    TicketStatus,
)
from app.repositories.paging import ordering, paginate

OPEN_ESCALATIONS = (EscalationStatus.PENDING, EscalationStatus.IN_REVIEW)


def get(
    session: Session,
    *,
    ticket_id: uuid.UUID | None = None,
    ticket_number: str | None = None,
    customer_id: uuid.UUID | None = None,
    for_update: bool = False,
) -> SupportTicket | None:
    if ticket_id is None and not ticket_number:
        return None
    query = select(SupportTicket)
    if ticket_id is not None:
        query = query.where(SupportTicket.id == ticket_id)
    if ticket_number:
        query = query.where(func.upper(SupportTicket.ticket_number) == ticket_number.upper())
    if customer_id is not None:
        query = query.where(SupportTicket.customer_id == customer_id)
    if for_update:
        query = query.with_for_update()
    return session.scalar(query)


def list_for_customer(session: Session, customer_id: uuid.UUID, *, limit: int = 20) -> list[SupportTicket]:
    return list(
        session.scalars(
            select(SupportTicket)
            .where(SupportTicket.customer_id == customer_id)
            .order_by(SupportTicket.created_at.desc(), SupportTicket.ticket_number)
            .limit(limit)
        )
    )


def page(
    session: Session,
    *,
    customer_id: uuid.UUID | None,
    status: TicketStatus | None,
    page: int,
    page_size: int,
    newest_first: bool = True,
) -> tuple[list[SupportTicket], int]:
    query = select(SupportTicket)
    if customer_id is not None:
        query = query.where(SupportTicket.customer_id == customer_id)
    if status is not None:
        query = query.where(SupportTicket.status == status)
    order_by = ordering(newest_first, SupportTicket.created_at, SupportTicket.ticket_number)
    return paginate(session, query, order_by, page=page, page_size=page_size)


def events(session: Session, ticket_id: uuid.UUID, *, include_internal: bool) -> list[TicketEvent]:
    query = select(TicketEvent).where(TicketEvent.ticket_id == ticket_id)
    if not include_internal:
        query = query.where(TicketEvent.is_internal.is_(False))
    return list(session.scalars(query.order_by(TicketEvent.sequence)))


def get_escalation(
    session: Session, escalation_id: uuid.UUID, *, for_update: bool = False
) -> EscalationRequest | None:
    query = select(EscalationRequest).where(EscalationRequest.id == escalation_id)
    if for_update:
        query = query.with_for_update()
    return session.scalar(query)


def escalation_by_key(session: Session, key: str) -> EscalationRequest | None:
    return session.scalar(select(EscalationRequest).where(EscalationRequest.idempotency_key == key))


def open_escalation_for_conversation(
    session: Session, conversation_id: uuid.UUID, customer_id: uuid.UUID
) -> EscalationRequest | None:
    return session.scalar(
        select(EscalationRequest)
        .where(
            EscalationRequest.conversation_id == conversation_id,
            EscalationRequest.customer_id == customer_id,
            EscalationRequest.escalation_status.in_(OPEN_ESCALATIONS),
        )
        .order_by(EscalationRequest.created_at.desc())
        .limit(1)
    )


def _pending():
    return select(EscalationRequest).where(
        EscalationRequest.requires_approval.is_(True),
        EscalationRequest.escalation_status.in_(OPEN_ESCALATIONS),
    )


def page_pending_approvals(
    session: Session, *, page: int, page_size: int, newest_first: bool = False
) -> tuple[list[EscalationRequest], int]:
    order_by = ordering(newest_first, EscalationRequest.created_at, EscalationRequest.id)
    query = _pending().options(selectinload(EscalationRequest.ticket))  # one query, not one per row
    return paginate(session, query, order_by, page=page, page_size=page_size)


def has_open_approval(session: Session, conversation_id: uuid.UUID) -> bool:
    found = _pending().where(EscalationRequest.conversation_id == conversation_id).limit(1)
    return session.scalar(found) is not None


def pending_approvals(session: Session, *, limit: int = 50) -> list[EscalationRequest]:
    return list(
        session.scalars(
            select(EscalationRequest)
            .where(
                EscalationRequest.requires_approval.is_(True),
                EscalationRequest.escalation_status.in_(OPEN_ESCALATIONS),
            )
            .order_by(EscalationRequest.created_at)
            .limit(limit)
        )
    )
