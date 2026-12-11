"""Order Agent tools. Every lookup is restricted to the owner of the order."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.authorization import Actor, customer_scope
from app.core.exceptions import RecordNotFoundError
from app.models import Order
from app.repositories import order_repository
from app.services import order_service
from app.tools import inputs, views
from app.tools.base import ToolBase, ToolResult


class OrderTools(ToolBase):
    def _order(self, session: Session, actor: Actor, ref: inputs.OrderRef) -> Order:
        order = order_repository.get(
            session, order_id=ref.order_id, order_number=ref.order_number,
            customer_id=customer_scope(session, actor),
        )
        if order is None:
            raise RecordNotFoundError("Order not found")
        return order

    def _read(self, name: str, actor: Actor, view, **ref: Any) -> ToolResult:
        def operation(session: Session):
            return view(self._order(session, actor, inputs.OrderRef(**ref)))

        return self._run(name, actor, operation)

    def get_order(self, actor: Actor, *, include_address: bool = False, **ref: Any) -> ToolResult:
        """``order_id`` or ``order_number``: status, items, tracking and delivery dates."""
        return self._read(
            "order.get", actor,
            lambda o: views.order_view(o, include_address=include_address, ids=self.include_ids), **ref
        )

    def get_status(self, actor: Actor, **ref: Any) -> ToolResult:
        return self._read("order.get_status", actor, views.order_summary, **ref)

    def get_items(self, actor: Actor, **ref: Any) -> ToolResult:
        return self._read("order.get_items", actor, views.item_views, **ref)

    def get_shipping(self, actor: Actor, **ref: Any) -> ToolResult:
        return self._read("order.get_shipping", actor, views.shipping_view, **ref)

    def list_orders(self, actor: Actor, customer_id: Any, *, delivery_state: Any = None,
                    limit: int = 10) -> ToolResult:
        """Newest first. ``delivery_state`` selects e.g. DELAYED, PENDING or CANCELLED orders."""

        def operation(session: Session):
            args = inputs.OrderList(customer_id=customer_id, delivery_state=delivery_state, limit=limit)
            customer_scope(session, actor, args.customer_id)
            orders = order_repository.list_for_customer(
                session, args.customer_id, limit=200 if args.delivery_state else args.limit
            )
            if args.delivery_state:
                orders = [o for o in orders if order_service.delivery_state(o) is args.delivery_state]
            return [views.order_summary(o) for o in orders[: args.limit]]

        return self._run("order.list", actor, operation)

    def page(self, actor: Actor, customer_id: Any, **paging: Any) -> ToolResult:
        def operation(session: Session):
            args = inputs.OrderPage(customer_id=customer_id, **paging)
            customer_scope(session, actor, args.customer_id)
            orders, total = order_repository.page(
                session, args.customer_id,
                page=args.page, page_size=args.page_size, newest_first=args.newest_first,
            )
            items = [views.order_summary(o, ids=self.include_ids) for o in orders]
            return {"items": items, "total": total, "page": args.page, "page_size": args.page_size}

        return self._run("order.page", actor, operation)

    def update_status(self, actor: Actor, status: Any, **ref: Any) -> ToolResult:
        """Staff only: record a status change that happened outside this system."""

        def operation(session: Session):
            args = inputs.OrderStatusChange(status=status, **ref)
            order = self._order(session, actor, args)
            order_service.update_status(session, actor, order, args.status)
            return views.order_summary(order)

        return self._run("order.update_status", actor, operation)
