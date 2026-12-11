"""Refund Agent tools: eligibility, requests and staff status changes.

None of them returns money. See ``app.services.refund_service``.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.authorization import Actor, customer_scope
from app.core.exceptions import RecordNotFoundError
from app.models import Order
from app.repositories import conversation_repository, order_repository, refund_repository
from app.services import refund_service
from app.tools import inputs, views
from app.tools.base import ToolBase, ToolResult


class RefundTools(ToolBase):
    def _order(self, session: Session, actor: Actor, order_number: str) -> Order:
        order = order_repository.get(
            session, order_number=order_number, customer_id=customer_scope(session, actor)
        )
        if order is None:
            raise RecordNotFoundError("Order not found")
        return order

    def check_eligibility(self, actor: Actor, order_number: str, **options: Any) -> ToolResult:
        def operation(session: Session):
            args = inputs.RefundCheck(order_number=order_number, **options)
            order = self._order(session, actor, args.order_number)
            report = refund_service.evaluate(
                session, order, self.rules,
                reason_code=args.reason_code, amount=args.amount, policy_sources=args.policy_sources,
            )
            return report.model_dump(mode="json")

        return self._run("refund.check_eligibility", actor, operation)

    def request_refund(self, actor: Actor, order_number: str, **options: Any) -> ToolResult:
        """Create a request in ``PENDING_APPROVAL`` (or ``APPROVED`` by the configured rules).

        ``data``: ``created``, ``eligibility`` (None when replayed), ``blockers``,
        ``review_reasons`` and ``refund`` (None when nothing could be requested).
        """

        def operation(session: Session):
            args = inputs.RefundSubmission(order_number=order_number, **options)
            order = self._order(session, actor, args.order_number)
            conversation_id = args.conversation_id
            if conversation_id is not None:
                conversation = conversation_repository.get(session, conversation_id)
                if conversation is None or conversation.customer_id != order.customer_id:
                    conversation_id = None
            report, refund, created = refund_service.request_refund(
                session, actor, order, self.rules,
                reason_code=args.reason_code, idempotency_key=args.idempotency_key,
                reason_text=args.reason_text, amount=args.amount,
                conversation_id=conversation_id, policy_sources=args.policy_sources,
            )
            summary = report.model_dump(mode="json") if report else {}
            return {
                "created": created,
                "eligibility": summary.get("eligibility"),
                "blockers": summary.get("blockers", []),
                "review_reasons": summary.get("review_reasons", []),
                "policy_sources": summary.get("policy_sources", []),
                "refund": views.refund_view(refund, ids=self.include_ids) if refund else None,
            }

        return self._run("refund.request", actor, operation)

    def get_refund(
        self, actor: Actor, refund_number: str | None = None, *, refund_id: Any = None
    ) -> ToolResult:
        def operation(session: Session):
            args = inputs.RefundLookup(refund_number=refund_number, refund_id=refund_id)
            refund = refund_repository.get(
                session, refund_id=args.refund_id, refund_number=args.refund_number,
                customer_id=customer_scope(session, actor),
            )
            if refund is None:
                raise RecordNotFoundError("Refund request not found")
            return views.refund_view(refund, staff=actor.is_staff, ids=self.include_ids)

        return self._run("refund.get", actor, operation)

    def page(self, actor: Actor, **filters: Any) -> ToolResult:
        """Customers get their own requests; staff all, optionally of one customer."""

        def operation(session: Session):
            args = inputs.RefundPage(**filters)
            refunds, total = refund_repository.page(
                session, customer_id=customer_scope(session, actor, args.customer_id), status=args.status,
                page=args.page, page_size=args.page_size, newest_first=args.newest_first,
            )
            items = [views.refund_view(r, staff=actor.is_staff, ids=self.include_ids) for r in refunds]
            return {"items": items, "total": total, "page": args.page, "page_size": args.page_size}

        return self._run("refund.page", actor, operation)

    def list_refunds(self, actor: Actor, customer_id: Any, *, order_number: str | None = None,
                     limit: int = 10) -> ToolResult:
        def operation(session: Session):
            args = inputs.RefundList(customer_id=customer_id, order_number=order_number, limit=limit)
            customer_scope(session, actor, args.customer_id)
            order_id = None
            if args.order_number:
                order = order_repository.get(
                    session, order_number=args.order_number, customer_id=args.customer_id
                )
                if order is None:
                    raise RecordNotFoundError("Order not found")
                order_id = order.id
            refunds = refund_repository.list_for_customer(
                session, args.customer_id, order_id=order_id, limit=args.limit
            )
            return [views.refund_view(r, staff=actor.is_staff) for r in refunds]

        return self._run("refund.list", actor, operation)

    def change_status(self, actor: Actor, refund_number: str, status: Any, notes: str = "") -> ToolResult:
        """Staff only. ``COMPLETED``/``FAILED`` need a payment provider and are refused."""

        def operation(session: Session):
            args = inputs.RefundChange(refund_number=refund_number, status=status, notes=notes)
            customer_scope(session, actor)
            refund = refund_repository.get(session, refund_number=args.refund_number, for_update=True)
            if refund is None:
                raise RecordNotFoundError("Refund request not found")
            refund_service.transition(session, actor, refund, args.status, notes=args.notes or None)
            return views.refund_view(refund, staff=True, ids=self.include_ids)

        return self._run("refund.change_status", actor, operation)
