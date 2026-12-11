from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, Numeric, String, Text, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import OrderStatus

if TYPE_CHECKING:
    from app.models.customer import Customer
    from app.models.order_item import OrderItem
    from app.models.payment import Payment
    from app.models.refund import Refund


class Order(UUIDPrimaryKeyMixin, Base):
    """Customer order. Orders are historical records and are never hard-deleted."""

    __tablename__ = "orders"

    customer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False
    )
    order_number: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    order_status: Mapped[OrderStatus] = mapped_column(
        str_enum(OrderStatus, "order_status", 30),
        nullable=False,
        default=OrderStatus.PENDING,
        server_default=OrderStatus.PENDING.value,
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    shipping_address: Mapped[str] = mapped_column(Text, nullable=False)
    tracking_number: Mapped[str | None] = mapped_column(String(100))
    estimated_delivery: Mapped[date | None] = mapped_column(Date)
    # Set only when the event is actually recorded; never estimated.
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ordered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    customer: Mapped[Customer] = relationship(back_populates="orders")
    payments: Mapped[list[Payment]] = relationship(
        back_populates="order", passive_deletes="all", order_by="Payment.created_at"
    )
    items: Mapped[list[OrderItem]] = relationship(
        back_populates="order", passive_deletes="all", order_by="OrderItem.product_name"
    )
    refunds: Mapped[list[Refund]] = relationship(
        back_populates="order", passive_deletes="all", order_by="Refund.created_at"
    )

    __table_args__ = (
        CheckConstraint("total_amount >= 0", name="total_non_negative"),
        Index("ix_orders_customer_status", "customer_id", "order_status"),
        Index("ix_orders_ordered_at", "ordered_at"),
        Index("ix_orders_tracking_number", "tracking_number"),
        Index("ix_orders_order_number_upper", text("upper(order_number)")),
    )

    def __repr__(self) -> str:
        return f"<Order {self.order_number} {self.order_status}>"
