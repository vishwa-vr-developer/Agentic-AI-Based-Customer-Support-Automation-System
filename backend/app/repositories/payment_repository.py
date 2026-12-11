from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.models import Order, Payment
from app.repositories.paging import ordering, paginate


def get(
    session: Session,
    *,
    payment_id: uuid.UUID | None = None,
    reference: str | None = None,
    customer_id: uuid.UUID | None = None,
) -> Payment | None:
    if payment_id is None and not reference:
        return None
    query = select(Payment).join(Order).options(joinedload(Payment.order))
    if payment_id is not None:
        query = query.where(Payment.id == payment_id)
    if reference:
        query = query.where(func.upper(Payment.payment_reference) == reference.upper())
    if customer_id is not None:
        query = query.where(Order.customer_id == customer_id)
    return session.scalar(query)


def for_order(session: Session, order_id: uuid.UUID) -> list[Payment]:
    return list(
        session.scalars(
            select(Payment)
            .options(joinedload(Payment.order))
            .where(Payment.order_id == order_id)
            .order_by(Payment.transaction_date.asc().nulls_last(), Payment.created_at, Payment.payment_reference)
        )
    )


def for_customer(session: Session, customer_id: uuid.UUID, *, limit: int = 20) -> list[Payment]:
    return list(
        session.scalars(
            select(Payment)
            .join(Order)
            .options(joinedload(Payment.order))
            .where(Order.customer_id == customer_id)
            .order_by(Order.ordered_at.desc(), Payment.created_at.desc())
            .limit(limit)
        )
    )


def page(
    session: Session, customer_id: uuid.UUID, *, page: int, page_size: int, newest_first: bool = True
) -> tuple[list[Payment], int]:
    """A customer's payment records, by order date."""
    query = (
        select(Payment)
        .join(Order)
        .options(joinedload(Payment.order))
        .where(Order.customer_id == customer_id)
    )
    order_by = ordering(newest_first, Order.ordered_at, Payment.created_at, Payment.id)
    return paginate(session, query, order_by, page=page, page_size=page_size)
