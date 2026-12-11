"""Refund submissions from the API and human decisions on approval requests.

Ties the Phase 6 tools to the workflow: a decision on a request that paused a
conversation resumes exactly that conversation; a request with no paused conversation
(for example a refund submitted through the API) is recorded directly.
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from typing import Any

from app.core.authorization import Actor
from app.core.exceptions import ConflictError
from app.models import EscalationStatus, RefundReason, RefundStatus, TicketPriority, UserRole
from app.schemas.agents import HumanDecision
from app.services.agent_service import AgentService
from app.services.refund_service import Eligibility
from app.tools.toolkit import SupportTools

logger = logging.getLogger(__name__)

_OPEN = (EscalationStatus.PENDING.value, EscalationStatus.IN_REVIEW.value)
NO_WORKFLOW = {"resumed": False, "status": "not_applicable"}


class RefundNotAllowedError(ConflictError):
    """The configured rules do not allow a request for this order."""

    def __init__(self, message: str, blockers: list[dict[str, str]]) -> None:
        super().__init__(message)
        self.blockers = blockers


def submit_refund(
    tools: SupportTools,
    actor: Actor,
    *,
    order_number: str,
    reason_code: RefundReason,
    reason_text: str | None,
    amount: Decimal | None,
    idempotency_key: str,
) -> dict[str, Any]:
    """A customer's refund request. It is never approved by the customer.

    No policy passages are retrieved here, so with
    ``REFUND_AUTO_APPROVAL_REQUIRES_POLICY`` (the default) a person always decides.
    """
    key = f"api:{actor.customer_id}:{idempotency_key}"
    result = tools.refunds.request_refund(
        actor, order_number, reason_code=reason_code, reason_text=reason_text,
        amount=amount, idempotency_key=key,
    ).unwrap()
    refund = result["refund"]
    needs_review = refund is None and result["eligibility"] == Eligibility.REVIEW_REQUIRED.value
    if refund is None and not needs_review:
        blockers = result["blockers"]
        message = blockers[0]["message"] if blockers else "A refund cannot be requested for this order"
        raise RefundNotAllowedError(message, blockers)

    ticket_number = None
    if needs_review or refund["status"] == RefundStatus.PENDING_APPROVAL.value:
        numbers = [refund["refund_number"]] if refund else []
        case = tools.approvals.open_case({
            "customer_id": actor.customer_id,
            "idempotency_key": f"refund:{numbers[0]}" if numbers else f"refund-review:{key}"[:200],
            "reason": "Refund approval required" if numbers else "Refund request needs a manual check",
            "priority": TicketPriority.MEDIUM,
            "category": "REFUND",
            "customer_message": reason_text or f"Refund requested for order {order_number}",
            "requires_approval": bool(numbers),
            "refund_numbers": numbers,
            "context": {
                "order_number": order_number,
                "refund_numbers": numbers,
                "refund_review": {"review_reasons": result["review_reasons"]},
            },
        })
        if case.ok:
            ticket_number = case.data["ticket_number"]
        elif not numbers:
            case.unwrap()  # nothing was stored at all: report the failure
        else:  # the request itself is stored; staff can still decide it by refund id
            logger.warning("Approval case could not be opened: %s", case.status.value)
    return {"created": result["created"], "refund": refund, "ticket_number": ticket_number}


def decide_approval(
    tools: SupportTools,
    agents: AgentService,
    actor: Actor,
    approval_id: uuid.UUID,
    *,
    approved: bool,
    reason: str,
) -> dict[str, Any]:
    """Approve or reject once.

    Raises:
        ConflictError / HumanReviewError: already decided, expired or not decidable.
    """
    request = tools.approvals.get(actor, approval_id).unwrap()
    wanted = (EscalationStatus.APPROVED if approved else EscalationStatus.REJECTED).value
    already = request["status"] not in _OPEN
    if already and request["status"] != wanted:
        raise ConflictError("This request has already been decided")

    workflow: dict[str, Any] = dict(NO_WORKFLOW)
    response = None
    if request["conversation_id"]:
        conversation_id = uuid.UUID(request["conversation_id"])
        response = agents.decide_approval(
            conversation_id,
            HumanDecision(approved=approved, reviewer_id=actor.user_id,
                          reviewer_role=UserRole(actor.type.value), notes=reason),
            escalation_id=approval_id,
            idempotency_key=request["idempotency_key"],
        )
        if response is not None:
            workflow = {
                "resumed": True, "status": response.status.value.lower(),
                "conversation_id": conversation_id, "customer_message": response.response,
            }
    if response is None:
        # The same decision again is only accepted while a conversation still waits for it.
        # Read again: someone else may have decided while we waited for the conversation.
        if already or tools.approvals.get(actor, approval_id).unwrap()["status"] not in _OPEN:
            raise ConflictError("This request has already been decided")
        tools.approvals.decide(
            actor, escalation_id=approval_id, reviewer_id=actor.user_id, approved=approved, notes=reason
        ).unwrap()
    updated = tools.approvals.get(actor, approval_id).unwrap()
    return {"approval": approval_payload(updated), "workflow": workflow}


def decide_refund(
    tools: SupportTools,
    agents: AgentService,
    actor: Actor,
    refund: dict[str, Any],
    *,
    approved: bool,
    reason: str,
) -> dict[str, Any]:
    """Decide a refund, through its approval request if one is open.

    ``refund`` is the staff view returned by ``refunds.get_refund``.
    """
    workflow: dict[str, Any] = dict(NO_WORKFLOW)
    request = None
    if refund.get("escalation_id"):
        found = tools.approvals.get(actor, refund["escalation_id"])
        request = found.data if found.ok else None
    if request and request["status"] in _OPEN:
        outcome = decide_approval(
            tools, agents, actor, uuid.UUID(refund["escalation_id"]), approved=approved, reason=reason
        )
        workflow = outcome["workflow"]
    else:
        status = RefundStatus.APPROVED if approved else RefundStatus.REJECTED
        tools.refunds.change_status(actor, refund["refund_number"], status, reason).unwrap()
    updated = tools.refunds.get_refund(actor, refund["refund_number"]).unwrap()
    return {"refund": updated, "workflow": workflow}


def approval_payload(approval: dict[str, Any]) -> dict[str, Any]:
    """The public (staff) form of a stored approval request."""
    view = {k: v for k, v in approval.items() if k not in ("escalation_id", "idempotency_key")}
    return {"approval_id": approval["escalation_id"], **view}
