"""What tools return: JSON-ready dictionaries with only the fields a caller needs.

Never included: password hashes, full postal addresses in order summaries, internal
ticket notes (for customers), or anything resembling card data.

``ids=True`` adds record UUIDs for API clients. Agents leave it off so that internal
identifiers never reach a model prompt.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.core.redaction import mask_email, mask_payment_method, mask_phone
from app.models import (
    Conversation,
    Customer,
    EscalationRequest,
    Message,
    Order,
    OrderStatus,
    Payment,
    PaymentStatus,
    Refund,
    SupportTicket,
    TicketEvent,
)
from app.services.order_service import delivery_state

_PAYMENT_OUTCOME = {
    PaymentStatus.COMPLETED: "SUCCESSFUL",
    PaymentStatus.PENDING: "PENDING",
    PaymentStatus.FAILED: "FAILED",
    PaymentStatus.REFUNDED: "REFUNDED",
    PaymentStatus.PARTIALLY_REFUNDED: "PARTIALLY_REFUNDED",
}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def customer_view(customer: Customer, *, staff: bool) -> dict[str, Any]:
    user = customer.user
    return {
        "customer_id": str(customer.id),
        "full_name": user.full_name,
        "email": user.email if staff else mask_email(user.email),
        "phone": customer.phone if staff else mask_phone(customer.phone),
        "city": customer.city,
        "country": customer.country,
        "member_since": customer.created_at.date().isoformat(),
    }


def account_view(customer: Customer) -> dict[str, Any]:
    return {
        "customer_id": str(customer.id),
        "account_active": customer.user.is_active,
        "email_verified": customer.user.is_verified,
    }


def item_views(order: Order) -> list[dict[str, Any]]:
    return [
        {"product_name": i.product_name, "quantity": i.quantity, "unit_price": str(i.unit_price)}
        for i in order.items
    ]


def order_summary(order: Order, *, ids: bool = False) -> dict[str, Any]:
    return {
        **({"order_id": str(order.id)} if ids else {}),
        "order_number": order.order_number,
        "status": order.order_status.value,
        "delivery_state": delivery_state(order).value,
        "total_amount": str(order.total_amount),
        # Orders have no currency column; it is known only from a payment.
        "currency": order.payments[0].currency if order.payments else None,
        "ordered_at": _iso(order.ordered_at),
    }


def shipping_view(order: Order, *, include_address: bool = True) -> dict[str, Any]:
    """Stored values only: ``None`` means the information is not available."""
    view = {
        "order_number": order.order_number,
        "status": order.order_status.value,
        "delivery_state": delivery_state(order).value,
        "tracking_number": order.tracking_number,
        "estimated_delivery": (
            order.estimated_delivery.isoformat()
            if order.estimated_delivery
            and order.order_status not in (OrderStatus.CANCELLED, OrderStatus.RETURNED)
            else None
        ),
        "delivered_at": _iso(order.delivered_at),
    }
    if include_address:
        view["shipping_address"] = order.shipping_address
    return view


def order_view(order: Order, *, include_address: bool = False, ids: bool = False) -> dict[str, Any]:
    return {
        **order_summary(order, ids=ids),
        **shipping_view(order, include_address=include_address),
        "items": item_views(order),
    }


def payment_view(payment: Payment) -> dict[str, Any]:
    return {
        "payment_id": str(payment.id),
        "order_number": payment.order.order_number,
        "transaction_reference": payment.payment_reference,
        "method": mask_payment_method(payment.payment_method),
        "status": payment.payment_status.value,
        "outcome": _PAYMENT_OUTCOME[payment.payment_status],
        "amount": str(payment.amount),
        "currency": payment.currency,
        "transaction_date": _iso(payment.transaction_date),
    }


def payment_risks(payments: list[Payment], failed_threshold: int) -> list[str]:
    """Signals that need a person. They never trigger any payment action."""
    risks: list[str] = []
    by_order: dict[Any, list[Payment]] = {}
    for payment in payments:
        by_order.setdefault(payment.order_id, []).append(payment)
    for group in by_order.values():
        paid = [p for p in group if p.payment_status is PaymentStatus.COMPLETED]
        if len(paid) > 1 and sum(p.amount for p in paid) > group[0].order.total_amount:
            risks.append("POSSIBLE_DUPLICATE_CHARGE")
        if sum(p.payment_status is PaymentStatus.FAILED for p in group) >= failed_threshold:
            risks.append("REPEATED_PAYMENT_FAILURES")
    return sorted(set(risks))


def refund_view(refund: Refund, *, staff: bool = False, ids: bool = False) -> dict[str, Any]:
    view = {
        **({"refund_id": str(refund.id)} if ids else {}),
        "refund_number": refund.refund_number,
        "order_number": refund.order.order_number,
        "status": refund.status.value,
        "amount": str(refund.amount),
        "currency": refund.currency,
        "reason_code": refund.reason_code.value,
        "requested_at": _iso(refund.created_at),
        "decided_at": _iso(refund.decided_at),
        # True only after a payment provider confirmed it.
        "money_returned": refund.completed_at is not None,
    }
    if staff:
        view.update(
            refund_id=str(refund.id),
            customer_id=str(refund.customer_id),
            payment_reference=refund.payment.payment_reference,
            reason_text=refund.reason_text,
            evaluation=refund.evaluation,
            decision_notes=refund.decision_notes,
            escalation_id=str(refund.escalation_id) if refund.escalation_id else None,
        )
    return view


def ticket_view(ticket: SupportTicket, *, staff: bool = False, ids: bool = False) -> dict[str, Any]:
    view = {
        **({"ticket_id": str(ticket.id)} if ids else {}),
        "ticket_number": ticket.ticket_number,
        "subject": ticket.subject,
        "category": ticket.category,
        "priority": ticket.priority.value,
        "status": ticket.status.value,
        "created_at": _iso(ticket.created_at),
        "resolved_at": _iso(ticket.resolved_at),
    }
    if staff:
        view.update(
            ticket_id=str(ticket.id),
            customer_id=str(ticket.customer_id),
            description=ticket.description,
            assigned_agent_id=str(ticket.assigned_agent_id) if ticket.assigned_agent_id else None,
            resolution_notes=ticket.resolution_notes,
            updated_at=_iso(ticket.updated_at),
        )
    return view


def event_view(event: TicketEvent, *, staff: bool = False) -> dict[str, Any]:
    view = {
        "type": event.event_type.value,
        "by": event.actor_type.value,
        "message": event.body,
        "old_value": event.old_value,
        "new_value": event.new_value,
        "at": _iso(event.created_at),
    }
    if staff:
        view.update(
            internal=event.is_internal,
            actor_user_id=str(event.actor_user_id) if event.actor_user_id else None,
        )
    return view


def conversation_view(conversation: Conversation, *, staff: bool = False) -> dict[str, Any]:
    view = {
        "conversation_id": str(conversation.id),
        "title": conversation.conversation_title,
        "status": conversation.conversation_status.value,
        "created_at": _iso(conversation.created_at),
    }
    if staff:
        view.update(customer_id=str(conversation.customer_id), archived_at=_iso(conversation.archived_at))
    return view


def message_view(message: Message, *, staff: bool = False) -> dict[str, Any]:
    view = {
        "message_id": str(message.id),
        "sender": message.sender_type.value,
        "content": message.message_content,
        "created_at": _iso(message.created_at),
    }
    if staff:
        view["agent_name"] = message.agent_name
    return view


def escalation_view(
    escalation: EscalationRequest, ticket: SupportTicket, *, staff: bool = True
) -> dict[str, Any]:
    view = {
        "escalation_id": str(escalation.id),
        "ticket_number": ticket.ticket_number,
        "status": escalation.escalation_status.value,
        "priority": escalation.priority.value,
        "requires_approval": escalation.requires_approval,
        "conversation_id": str(escalation.conversation_id) if escalation.conversation_id else None,
        "reason": escalation.reason,
        "context": escalation.context,
        "decided_by_id": str(escalation.decided_by_id) if escalation.decided_by_id else None,
        "decided_at": _iso(escalation.resolved_at),
        "decision_notes": escalation.resolution_notes,
    }
    if not staff:  # why and how it is handled is internal
        for key in ("reason", "context", "conversation_id", "decided_by_id", "decision_notes"):
            del view[key]
    return view
