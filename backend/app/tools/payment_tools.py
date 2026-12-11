"""Payment Agent tools. Read-only; every successful lookup is audited."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.authorization import Actor, customer_scope
from app.core.exceptions import RecordNotFoundError
from app.models import Payment
from app.repositories import audit_repository, order_repository, payment_repository
from app.tools import inputs, views
from app.tools.base import ToolBase, ToolResult


class PaymentTools(ToolBase):
    def _report(self, session: Session, actor: Actor, action: str, payments: list[Payment]) -> dict[str, Any]:
        for payment in payments:
            audit_repository.record(session, actor, action, "payment", payment.id)
        return {
            "payments": [views.payment_view(p) for p in payments],
            "risk_flags": views.payment_risks(payments, self.rules.payment_failed_attempts_threshold),
        }

    def get_payment(self, actor: Actor, **ref: Any) -> ToolResult:
        """``payment_id`` or transaction ``reference``."""

        def operation(session: Session):
            args = inputs.PaymentRef(**ref)
            payment = payment_repository.get(
                session, payment_id=args.payment_id, reference=args.reference,
                customer_id=customer_scope(session, actor),
            )
            if payment is None:
                raise RecordNotFoundError("Payment not found")
            # Risk is judged over all attempts for the same order.
            siblings = payment_repository.for_order(session, payment.order_id)
            audit_repository.record(session, actor, "payment.viewed", "payment", payment.id)
            view = views.payment_view(payment)
            if self.include_ids:
                view["order_id"] = str(payment.order_id)
            return {
                "payments": [view],
                "risk_flags": views.payment_risks(siblings, self.rules.payment_failed_attempts_threshold),
            }

        return self._run("payment.get", actor, operation)

    def get_for_order(self, actor: Actor, **ref: Any) -> ToolResult:
        """All payment attempts of an order (``order_id`` or ``order_number``)."""

        def operation(session: Session):
            args = inputs.OrderRef(**ref)
            order = order_repository.get(
                session, order_id=args.order_id, order_number=args.order_number,
                customer_id=customer_scope(session, actor),
            )
            if order is None:
                raise RecordNotFoundError("Order not found")
            return self._report(session, actor, "payment.viewed", payment_repository.for_order(session, order.id))

        return self._run("payment.get_for_order", actor, operation)

    def page(self, actor: Actor, customer_id: Any, **paging: Any) -> ToolResult:
        """One page of a customer's payments, masked and audited like any other lookup."""

        def operation(session: Session):
            args = inputs.OrderPage(customer_id=customer_id, **paging)
            customer_scope(session, actor, args.customer_id)
            payments, total = payment_repository.page(
                session, args.customer_id,
                page=args.page, page_size=args.page_size, newest_first=args.newest_first,
            )
            items = []
            for payment in payments:
                view = views.payment_view(payment)
                if self.include_ids:
                    view["order_id"] = str(payment.order_id)
                items.append(view)
            audit_repository.record_many(session, actor, "payment.listed", "payment", [p.id for p in payments])
            return {"items": items, "total": total, "page": args.page, "page_size": args.page_size}

        return self._run("payment.page", actor, operation)

    def list_payments(self, actor: Actor, customer_id: Any, *, limit: int = 20) -> ToolResult:
        def operation(session: Session):
            args = inputs.CustomerRef(customer_id=customer_id, limit=limit)
            customer_scope(session, actor, args.customer_id)
            payments = payment_repository.for_customer(session, args.customer_id, limit=args.limit)
            return self._report(session, actor, "payment.listed", payments)

        return self._run("payment.list", actor, operation)
