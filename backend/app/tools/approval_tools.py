"""Escalation and human-approval tools (Human Escalation Agent and agent service)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.authorization import Actor, verify_staff
from app.core.exceptions import RecordNotFoundError
from app.models import EscalationRequest
from app.repositories import refund_repository, ticket_repository
from app.services import approval_service
from app.tools import inputs, views
from app.tools.base import ToolBase, ToolResult


class ApprovalTools(ToolBase):
    def open_case(self, case: dict[str, Any]) -> ToolResult:
        """Store the hand-over (ticket + escalation request). Idempotent per key."""
        actor = Actor.system()

        def operation(session: Session):
            request = approval_service.CaseRequest.model_validate(case)
            escalation, ticket = approval_service.open_case(session, request, self.rules)
            return views.escalation_view(escalation, ticket)

        return self._run("escalation.open", actor, operation)

    def decide(self, actor: Actor, **decision: Any) -> ToolResult:
        """Staff only: ``escalation_id``, ``reviewer_id``, ``approved``, ``notes``."""

        def operation(session: Session):
            args = inputs.Decision(**decision)
            escalation = approval_service.record_decision(
                session, args.escalation_id, args.reviewer_id, approved=args.approved, notes=args.notes,
                expiry_hours=self.rules.approval_expiry_hours,
            )
            return views.escalation_view(escalation, escalation.ticket)

        return self._run("escalation.decide", actor, operation)

    def _detail(self, escalation: EscalationRequest) -> dict[str, Any]:
        deadline = approval_service.expires_at(escalation, self.rules.approval_expiry_hours)
        return {
            **views.escalation_view(escalation, escalation.ticket),
            "customer_id": str(escalation.customer_id),
            "requested_at": escalation.created_at.isoformat(),
            "expires_at": deadline.isoformat() if deadline else None,
        }

    def get(self, actor: Actor, escalation_id: Any) -> ToolResult:
        """Staff only: an approval request with its context and linked refunds."""

        def operation(session: Session):
            verify_staff(session, actor)
            args = inputs.ApprovalRef(escalation_id=escalation_id)
            escalation = ticket_repository.get_escalation(session, args.escalation_id)
            if escalation is None or not escalation.requires_approval:
                raise RecordNotFoundError("Approval request not found")
            return {
                **self._detail(escalation),
                # Internal: identifies the paused turn when its state lacks the request id.
                "idempotency_key": escalation.idempotency_key,
                "refunds": [
                    views.refund_view(r, staff=True)
                    for r in refund_repository.for_escalation(session, escalation.id)
                ],
            }

        return self._run("escalation.get", actor, operation)

    def page_pending(self, actor: Actor, **paging: Any) -> ToolResult:
        def operation(session: Session):
            verify_staff(session, actor)
            args = inputs.Page(**paging)
            requests, total = ticket_repository.page_pending_approvals(
                session, page=args.page, page_size=args.page_size, newest_first=args.newest_first
            )
            items = [self._detail(e) for e in requests]
            return {"items": items, "total": total, "page": args.page, "page_size": args.page_size}

        return self._run("escalation.page_pending", actor, operation)

    def list_pending(self, actor: Actor, limit: int = 50) -> ToolResult:
        def operation(session: Session):
            verify_staff(session, actor)
            return [
                views.escalation_view(e, e.ticket)
                for e in ticket_repository.pending_approvals(session, limit=max(1, min(limit, 200)))
            ]

        return self._run("escalation.list_pending", actor, operation)
