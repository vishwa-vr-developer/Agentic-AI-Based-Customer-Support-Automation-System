"""Payment Agent: read-only. It never processes, reverses or retries a payment."""

from __future__ import annotations

import re
import uuid
from typing import Any

from app.agents import rules
from app.agents.base import (
    LOOKUP_SUMMARIES,
    AgentDependencies,
    ToolCalls,
    customer_actor,
    entity,
    lookup_status,
    result_update,
    verified_context,
)
from app.schemas.agents import (
    AgentName,
    AgentResult,
    PaymentLookupRequest,
    PaymentOperation,
    ResultStatus,
)
from app.workflows.state import SupportState


def _operation(message: str) -> PaymentOperation:
    text = message.lower()
    if re.search(r"\b(fail\w*|declined|unsuccessful|error)\b", text):
        return PaymentOperation.FAILURE_INVESTIGATION
    if re.search(r"\b(pending|processing|stuck)\b", text):
        return PaymentOperation.PENDING_CHECK
    if re.search(r"\b(history|all (my )?payments|statement)\b", text):
        return PaymentOperation.HISTORY
    if re.search(r"\b(confirm\w*|receipt|went through|successful)\b", text):
        return PaymentOperation.CONFIRMATION
    return PaymentOperation.STATUS


class PaymentAgent:
    name = AgentName.PAYMENT

    def __init__(self, deps: AgentDependencies) -> None:
        self.deps = deps

    def __call__(self, state: SupportState) -> dict[str, Any]:
        data, errors = verified_context(state, "payment_context", self.name)
        message = state["user_message"]
        request = PaymentLookupRequest(
            customer_id=uuid.UUID(state["customer_id"]),
            operation=_operation(message),
            order_number=entity(state, "order_number"),
            payment_reference=entity(state, "payment_reference"),
        )
        details: dict[str, Any] = {
            "lookup_request": request.model_dump(mode="json"),
            "is_dispute": bool(rules.PAYMENT_DISPUTE.search(message)),
        }
        identified = request.order_number or request.payment_reference
        calls = ToolCalls(self.name)
        if not data and self.deps.tools and (identified or request.operation is PaymentOperation.HISTORY):
            result = self._look_up(state, request, details, calls)
        elif data:
            details["payment"] = data
            result = AgentResult(agent=self.name, status=ResultStatus.DATA_AVAILABLE, verified=True,
                                 summary="Verified payment information is available.", details=details)
        elif identified or request.operation is PaymentOperation.HISTORY:
            result = AgentResult(
                agent=self.name, status=ResultStatus.LOOKUP_PENDING, details=details,
                summary="Payment records have not been looked up; no payment status is confirmed.",
            )
        else:
            result = AgentResult(
                agent=self.name, status=ResultStatus.NEEDS_INFORMATION, details=details,
                summary="An order number or payment reference is needed.",
                missing_information=["order number or payment reference"],
            )
        return {**result_update(result), "error_messages": errors + calls.errors, "tool_log": calls.log}

    def _look_up(
        self, state: SupportState, request: PaymentLookupRequest, details: dict[str, Any], calls: ToolCalls
    ) -> AgentResult:
        actor = customer_actor(state)
        payments = self.deps.tools.payments
        if request.payment_reference:
            found = calls.add(payments.get_payment(actor, reference=request.payment_reference))
        elif request.order_number:
            found = calls.add(payments.get_for_order(actor, order_number=request.order_number))
        else:
            found = calls.add(payments.list_payments(actor, request.customer_id, limit=10))
        status = lookup_status(found)
        summary = LOOKUP_SUMMARIES.get(status, "")
        if found.ok:
            details["payment"] = {"payments": found.data["payments"]}
            details["risk_flags"] = found.data["risk_flags"]
            details["high_risk"] = bool(found.data["risk_flags"])
            summary = (
                "Payment records were read from the database."
                if found.data["payments"]
                else "No payment is recorded for this request."
            )
        return AgentResult(
            agent=self.name, status=status, summary=summary,
            verified=status is ResultStatus.DATA_AVAILABLE, details=details,
        )
