from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models import OPEN_REFUND_STATUSES, Refund, RefundStatus
from app.repositories.paging import ordering, paginate


def _query():
    return select(Refund).options(joinedload(Refund.order), joinedload(Refund.payment))


def get(
    session: Session,
    *,
    refund_id: uuid.UUID | None = None,
    refund_number: str | None = None,
    customer_id: uuid.UUID | None = None,
    for_update: bool = False,
) -> Refund | None:
    if refund_id is None and not refund_number:
        return None
    query = _query()
    if refund_id is not None:
        query = query.where(Refund.id == refund_id)
    if refund_number:
        query = query.where(func.upper(Refund.refund_number) == refund_number.upper())
    if customer_id is not None:
        query = query.where(Refund.customer_id == customer_id)
    if for_update:
        query = query.with_for_update(of=Refund)
    return session.scalar(query)


def by_idempotency_key(session: Session, key: str) -> Refund | None:
    return session.scalar(_query().where(Refund.idempotency_key == key))


def open_for_order(session: Session, order_id: uuid.UUID) -> Refund | None:
    return session.scalar(
        _query().where(Refund.order_id == order_id, Refund.status.in_(OPEN_REFUND_STATUSES))
    )


def was_rejected(session: Session, order_id: uuid.UUID) -> bool:
    found = select(Refund.id).where(Refund.order_id == order_id, Refund.status == RefundStatus.REJECTED)
    return session.scalar(found.limit(1)) is not None


def claimed_amount(session: Session, payment_id: uuid.UUID) -> Decimal:
    """Money already refunded or promised against a payment."""
    total = session.scalar(
        select(func.coalesce(func.sum(Refund.amount), 0)).where(
            Refund.payment_id == payment_id, Refund.status != RefundStatus.REJECTED
        )
    )
    return Decimal(total)


def count_since(session: Session, customer_id: uuid.UUID, since: datetime) -> int:
    return session.scalar(
        select(func.count(Refund.id)).where(Refund.customer_id == customer_id, Refund.created_at >= since)
    )


def list_for_customer(
    session: Session, customer_id: uuid.UUID, *, order_id: uuid.UUID | None = None, limit: int = 20
) -> list[Refund]:
    query = _query().where(Refund.customer_id == customer_id)
    if order_id is not None:
        query = query.where(Refund.order_id == order_id)
    return list(session.scalars(query.order_by(Refund.created_at.desc(), Refund.refund_number).limit(limit)))


def page(
    session: Session,
    *,
    customer_id: uuid.UUID | None,
    status: RefundStatus | None,
    page: int,
    page_size: int,
    newest_first: bool = True,
) -> tuple[list[Refund], int]:
    # Related rows are fetched for the page only: joining them before the sort made
    # PostgreSQL join the whole order and payment tables to return one page.
    query = select(Refund).options(selectinload(Refund.order), selectinload(Refund.payment))
    if customer_id is not None:
        query = query.where(Refund.customer_id == customer_id)
    if status is not None:
        query = query.where(Refund.status == status)
    order_by = ordering(newest_first, Refund.created_at, Refund.refund_number)
    return paginate(session, query, order_by, page=page, page_size=page_size)


def for_escalation(session: Session, escalation_id: uuid.UUID) -> list[Refund]:
    return list(session.scalars(_query().where(Refund.escalation_id == escalation_id)))


def add(session: Session, refund: Refund) -> Refund:
    session.add(refund)
    session.flush()
    return refund
