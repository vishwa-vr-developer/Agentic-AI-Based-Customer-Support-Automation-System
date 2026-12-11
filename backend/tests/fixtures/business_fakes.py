"""A small fictional shop for the Phase 6 tests (real PostgreSQL, rolled back afterwards)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.authorization import Actor
from app.core.business_rules import BusinessRules
from app.models import (
    Customer,
    Order,
    OrderItem,
    OrderStatus,
    Payment,
    PaymentStatus,
    Product,
    User,
    UserRole,
)
from app.tools.toolkit import SupportTools
from tests.fixtures.helpers import make_customer, make_user, unique


def rules(**overrides: Any) -> BusinessRules:
    """Defaults only: independent of the developer's .env."""
    return BusinessRules(_env_file=None, **overrides)


def add_order(
    session: Session,
    customer: Customer,
    *,
    status: OrderStatus = OrderStatus.DELIVERED,
    total: str = "100.00",
    delivered_days_ago: int | None = 2,
    payments: tuple[PaymentStatus, ...] = (PaymentStatus.COMPLETED,),
    **fields: Any,
) -> Order:
    now = datetime.now(UTC)
    delivered = status in (OrderStatus.DELIVERED, OrderStatus.RETURNED) and delivered_days_ago is not None
    order = Order(
        customer_id=customer.id,
        order_number=unique("ORD"),
        order_status=status,
        total_amount=Decimal(total),
        shipping_address="1 Secret Street, Testville",
        delivered_at=now - timedelta(days=delivered_days_ago) if delivered else None,
        **fields,
    )
    session.add(order)
    session.flush()
    product = session.scalar(select(Product).limit(1))
    if product is None:
        product = Product(product_name=unique("Lamp"), price=Decimal("100.00"), stock_quantity=3)
        session.add(product)
        session.flush()
    session.add(OrderItem(order_id=order.id, product_id=product.id, product_name=product.product_name,
                          quantity=1, unit_price=Decimal(total)))
    for index, payment_status in enumerate(payments):
        session.add(Payment(
            order_id=order.id,
            payment_reference=unique("PAY"),
            payment_method="UPI",
            payment_status=payment_status,
            amount=Decimal(total),
            currency="INR",
            transaction_date=now - timedelta(days=5, minutes=-index),
        ))
    session.flush()
    return order


@dataclass
class Shop:
    factory: Callable[[], Session]
    tools: SupportTools
    customer: Customer
    other: Customer
    agent: User
    admin: User

    @property
    def me(self) -> Actor:
        return Actor.customer(self.customer.id)

    @property
    def stranger(self) -> Actor:
        return Actor.customer(self.other.id)

    @property
    def staff(self) -> Actor:
        return Actor.staff(self.agent.id, UserRole.SUPPORT_AGENT)

    def with_rules(self, **overrides: Any) -> SupportTools:
        return SupportTools.create(self.factory, rules(**overrides))

    def order(self, customer: Customer | None = None, **fields: Any) -> Order:
        with self.factory() as session:
            order = add_order(session, customer or self.customer, **fields)
            session.commit()
            return order

    def query(self, model: type, **filters: Any) -> list[Any]:
        with self.factory() as session:
            return list(session.scalars(select(model).filter_by(**filters)).unique())


def build_shop(factory: Callable[[], Session]) -> Shop:
    with factory() as session:
        shop = Shop(
            factory=factory,
            tools=SupportTools.create(factory, rules()),
            customer=make_customer(session),
            other=make_customer(session),
            agent=make_user(session, UserRole.SUPPORT_AGENT),
            admin=make_user(session, UserRole.ADMIN),
        )
        session.commit()
    return shop
