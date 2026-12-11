"""Order facts derived from stored values, and the staff-only status change."""

from __future__ import annotations

from datetime import UTC, date, datetime
from enum import StrEnum

from sqlalchemy.orm import Session

from app.core.authorization import Actor, verify_staff
from app.core.business_rules import ORDER_TRANSITIONS
from app.core.exceptions import InvalidTransitionError
from app.models import Order, OrderStatus
from app.repositories import audit_repository


class DeliveryState(StrEnum):
    PENDING = "PENDING"  # not shipped yet
    IN_TRANSIT = "IN_TRANSIT"
    DELAYED = "DELAYED"  # past the stored estimated delivery date and not delivered
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"
    RETURNED = "RETURNED"


_SETTLED = {
    OrderStatus.DELIVERED: DeliveryState.DELIVERED,
    OrderStatus.CANCELLED: DeliveryState.CANCELLED,
    OrderStatus.RETURNED: DeliveryState.RETURNED,
}


def delivery_state(order: Order, today: date | None = None) -> DeliveryState:
    if order.order_status in _SETTLED:
        return _SETTLED[order.order_status]
    today = today or datetime.now(UTC).date()
    if order.estimated_delivery is not None and order.estimated_delivery < today:
        return DeliveryState.DELAYED
    if order.order_status in (OrderStatus.SHIPPED, OrderStatus.OUT_FOR_DELIVERY):
        return DeliveryState.IN_TRANSIT
    return DeliveryState.PENDING


def update_status(session: Session, actor: Actor, order: Order, status: OrderStatus) -> Order:
    """Record a real-world status change reported by staff. No shipping system is called."""
    verify_staff(session, actor)
    previous = order.order_status
    if status not in ORDER_TRANSITIONS[previous]:
        raise InvalidTransitionError(f"An order cannot change from {previous} to {status}")
    order.order_status = status
    if status is OrderStatus.DELIVERED:
        order.delivered_at = datetime.now(UTC)
    elif status is OrderStatus.CANCELLED:
        order.cancelled_at = datetime.now(UTC)
    session.flush()
    audit_repository.record(
        session, actor, "order.status_changed", "order", order.id, old=previous.value, new=status.value
    )
    return order
