from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models import Order, OrderItem, OrderStatus
from app.repositories.paging import ordering, paginate


def get(
    session: Session,
    *,
    order_id: uuid.UUID | None = None,
    order_number: str | None = None,
    customer_id: uuid.UUID | None = None,
) -> Order | None:
    if order_id is None and not order_number:
        return None
    query = select(Order).options(selectinload(Order.items), selectinload(Order.payments))
    if order_id is not None:
        query = query.where(Order.id == order_id)
    if order_number:
        query = query.where(func.upper(Order.order_number) == order_number.upper())
    if customer_id is not None:
        query = query.where(Order.customer_id == customer_id)
    return session.scalar(query)


def lock(session: Session, order_id: uuid.UUID) -> None:
    """Row lock until the transaction ends: serialises refund requests for one order."""
    session.execute(select(Order.id).where(Order.id == order_id).with_for_update())


def list_for_customer(
    session: Session,
    customer_id: uuid.UUID,
    *,
    limit: int = 10,
    statuses: Sequence[OrderStatus] | None = None,
) -> list[Order]:
    query = (
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.payments))
        .where(Order.customer_id == customer_id)
        .order_by(Order.ordered_at.desc(), Order.order_number.desc())
        .limit(limit)
    )
    if statuses:
        query = query.where(Order.order_status.in_(statuses))
    return list(session.scalars(query))


def page(
    session: Session, customer_id: uuid.UUID, *, page: int, page_size: int, newest_first: bool = True
) -> tuple[list[Order], int]:
    query = (
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.payments))
        .where(Order.customer_id == customer_id)
    )
    order_by = ordering(newest_first, Order.ordered_at, Order.order_number)
    return paginate(session, query, order_by, page=page, page_size=page_size)


def add_item(session: Session, item: OrderItem) -> OrderItem:
    session.add(item)
    session.flush()
    return item
