"""Refund Management Agent.

It checks eligibility and opens refund *requests*; it never returns money and the language
model decides nothing. Eligibility comes from the refund tools (configured business rules
over database records) or from verified backend data (``refund_context``). Retrieved
policy passages are attached as references for the reviewer.
"""

from __future__ import annotations

import logging
import re
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from app.agents import rules
from app.agents.base import (
    LOOKUP_SUMMARIES,
    AgentDependencies,
    ToolCalls,
    customer_actor,
    entity,
    error_entry,
    lookup_status,
    result_update,
    verified_context,
)
from app.models.enums import RefundReason
from app.schemas.agents import (
    AgentName,
    AgentResult,
    RefundEvaluationRequest,
    RefundOperation,
    RefundRecommendation,
    ResultStatus,
    RetrievalRequest,
)
from app.workflows.state import SupportState

logger = logging.getLogger(__name__)

NO_MONEY_MOVED = "No money has been returned yet."


def _operation(message: str) -> RefundOperation:
    text = message.lower()
    if re.search(r"\b(history|past refunds|previous refunds)\b", text):
        return RefundOperation.HISTORY
    if re.search(r"(status|where is|when will|not (yet )?(received|got|credited)|still waiting)", text):
        return RefundOperation.STATUS
    if (
        rules.ELIGIBILITY_QUESTION.search(message)
        and rules.QUESTION_FORM.search(message)
        and not rules.EXPLICIT_REFUND_REQUEST.search(message)
    ):
        return RefundOperation.ELIGIBILITY
    return RefundOperation.NEW_REQUEST


def _eligibility_answer(order: str, report: dict[str, Any], window_days: int) -> str:
    """What to tell a customer who asked whether a refund is possible. Nothing was recorded."""
    if report["eligibility"] == "NOT_ELIGIBLE":
        why = ". ".join(b["message"] for b in report["blockers"])
        return (
            f"Order {order} can't be refunded at the moment. {why}. "
            "If you think this is wrong, you can ask to speak with our support team."
        )
    codes = {finding["code"] for finding in report["review_reasons"]}
    if not codes - {"REASON_MISSING"}:
        answer = f"Based on our records, order {order} is within our refund conditions."
    elif "OUTSIDE_WINDOW" in codes:
        answer = (
            f"Order {order} was delivered more than {window_days} days ago, outside the refund window, "
            "so a member of our team would have to review a request."
        )
    elif "ORDER_NOT_COMPLETE" in codes:
        answer = (
            f"Order {order} is not recorded as delivered yet, so a member of our team would have "
            "to review a request."
        )
    else:
        answer = f"A refund for order {order} would have to be reviewed by a member of our team."
    return (
        f"{answer} I haven't opened a refund request. To open one, reply "
        f"\"I want a refund for order {order}\" and tell me why."
    )


def stated_amount(state: SupportState) -> Decimal | None:
    """The classifier's amount, only if that number really appears in the message."""
    try:
        claimed = Decimal(str(entity(state, "amount")))
    except InvalidOperation:
        return None
    text = rules.IDENTIFIER_TOKEN.sub(" ", state["user_message"])
    numbers = (Decimal(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text))
    return claimed if claimed in numbers else None


class RefundAgent:
    name = AgentName.REFUND

    def __init__(self, deps: AgentDependencies) -> None:
        self.deps = deps

    def __call__(self, state: SupportState) -> dict[str, Any]:
        data, errors = verified_context(state, "refund_context", self.name)
        order_data, order_errors = verified_context(state, "order_context", self.name)
        number = (
            entity(state, "order_number")
            or (data or {}).get("order_number")
            or (order_data or {}).get("order_number")
        )
        request = RefundEvaluationRequest(
            customer_id=uuid.UUID(state["customer_id"]),
            operation=_operation(state["user_message"]),
            order_number=number,
            reason=state["user_message"][:500],
        )
        if not data and self.deps.tools:
            return self._with_tools(state, request, errors + order_errors)

        recommendation, needs_approval, missing = RefundRecommendation.NONE, False, []
        if request.operation is not RefundOperation.NEW_REQUEST:
            if data:
                status, summary = ResultStatus.DATA_AVAILABLE, "Verified refund information is available."
            elif number or request.operation is RefundOperation.HISTORY:
                status, summary = ResultStatus.LOOKUP_PENDING, "Refund records have not been looked up."
            else:
                status, summary = ResultStatus.NEEDS_INFORMATION, "An order number is needed."
                missing = ["order number"]
        elif not number:
            status, summary = ResultStatus.NEEDS_INFORMATION, "An order number is needed."
            missing = ["order number"]
        elif data and data.get("eligible") is True:
            status = ResultStatus.DATA_AVAILABLE
            recommendation, needs_approval = RefundRecommendation.ELIGIBLE_PENDING_APPROVAL, True
            summary = "Verified data indicates eligibility; a human must approve. Nothing has been refunded."
        elif data and data.get("eligible") is False:
            status = ResultStatus.DATA_AVAILABLE
            recommendation = RefundRecommendation.NOT_ELIGIBLE
            summary = "Verified data indicates the order is not eligible for a refund."
        else:
            status = ResultStatus.LOOKUP_PENDING
            recommendation, needs_approval = RefundRecommendation.MANUAL_REVIEW, True
            summary = "Eligibility is unverified; the request needs human review. Nothing has been refunded."

        details: dict[str, Any] = {"refund": data} if data else {}
        return self._finish(
            request, status, summary, details, errors + order_errors,
            recommendation=recommendation, needs_approval=needs_approval, missing=missing,
        )

    # ------------------------------------------------------------ database path
    def _with_tools(
        self, state: SupportState, request: RefundEvaluationRequest, errors: list[dict[str, str]]
    ) -> dict[str, Any]:
        actor, refunds = customer_actor(state), self.deps.tools.refunds
        calls = ToolCalls(self.name)

        if request.operation in (RefundOperation.STATUS, RefundOperation.HISTORY):
            found = calls.add(refunds.list_refunds(actor, request.customer_id, order_number=request.order_number))
            status = lookup_status(found)
            summary = LOOKUP_SUMMARIES.get(status, "")
            details: dict[str, Any] = {}
            if found.ok:
                details["refunds"] = found.data
                summary = (
                    "Refund records were read from the database."
                    if found.data
                    else "No refund request is recorded."
                )
            return self._finish(request, status, summary, details, errors, calls=calls)

        if not request.order_number:
            return self._finish(
                request, ResultStatus.NEEDS_INFORMATION, "An order number is needed.", {}, errors,
                missing=["order number"], calls=calls,
            )

        reason = rules.refund_reason(state["user_message"])
        if request.operation is RefundOperation.ELIGIBILITY:
            return self._eligibility(state, request, reason, errors, calls)
        sources = self._policy_sources(state, reason.value, errors)
        found = calls.add(refunds.request_refund(
            actor,
            request.order_number,
            reason_code=reason,
            reason_text=request.reason,
            amount=stated_amount(state),
            idempotency_key=(
                f"{state.get('conversation_id')}:{state.get('turn_id')}:{request.order_number.lower()}"
            ),
            conversation_id=state.get("conversation_id"),
            policy_sources=sources,
        ))
        if not found.ok:
            status = lookup_status(found)
            return self._finish(
                request, status, LOOKUP_SUMMARIES[status], {}, errors, calls=calls
            )
        return self._outcome(request, found.data, errors, calls)

    def _eligibility(
        self,
        state: SupportState,
        request: RefundEvaluationRequest,
        reason: RefundReason,
        errors: list[dict[str, str]],
        calls: ToolCalls,
    ) -> dict[str, Any]:
        refunds = self.deps.tools.refunds
        found = calls.add(refunds.check_eligibility(
            customer_actor(state), request.order_number, reason_code=reason, amount=stated_amount(state)
        ))
        if not found.ok:
            status = lookup_status(found)
            return self._finish(request, status, LOOKUP_SUMMARIES[status], {}, errors, calls=calls)
        report = found.data
        answer = _eligibility_answer(
            request.order_number.upper(), report,
            refunds.rules.refund_window_for(RefundReason(report["reason_code"])),
        )
        return self._finish(
            request, ResultStatus.DATA_AVAILABLE, "Eligibility was checked; no request was recorded.",
            {"customer_message": answer, "eligibility": report["eligibility"]}, errors,
            recommendation=(
                RefundRecommendation.NOT_ELIGIBLE
                if report["eligibility"] == "NOT_ELIGIBLE"
                else RefundRecommendation.NONE
            ),
            calls=calls,
        )

    def _outcome(
        self,
        request: RefundEvaluationRequest,
        data: dict[str, Any],
        errors: list[dict[str, str]],
        calls: ToolCalls,
    ) -> dict[str, Any]:
        refund, order = data["refund"], request.order_number.upper()
        details: dict[str, Any] = {"refund": refund} if refund else {}
        recommendation, needs_approval = RefundRecommendation.NONE, False

        if refund is None and data["eligibility"] == "NOT_ELIGIBLE":
            recommendation = RefundRecommendation.NOT_ELIGIBLE
            why = ". ".join(b["message"] for b in data["blockers"])
            summary = f"No refund request can be opened: {why}."
            details["customer_message"] = (
                f"I can't open a refund request for order {order}. {why}. "
                "If you think this is wrong, you can ask to speak with our support team."
            )
        elif refund and refund["status"] == "APPROVED":
            recommendation = RefundRecommendation.AUTO_APPROVED
            summary = "The request was approved by the configured rules. No money has been returned."
            details["customer_message"] = (
                f"Your refund request {refund['refund_number']} for order {order} "
                f"({refund['amount']} {refund['currency']}) has been approved. {NO_MONEY_MOVED} "
                "The approved amount still has to be processed."
            )
        elif refund and refund["status"] != "PENDING_APPROVAL":
            summary = f"This request already exists with status {refund['status']}."
            details["customer_message"] = (
                f"Your refund request {refund['refund_number']} for order {order} is recorded as "
                f"{refund['status'].replace('_', ' ').lower()}."
            )
        else:
            needs_approval = True
            recommendation = (
                RefundRecommendation.ELIGIBLE_PENDING_APPROVAL
                if data["eligibility"] == "ELIGIBLE"
                else RefundRecommendation.MANUAL_REVIEW
            )
            summary = "The refund request needs human approval. Nothing has been refunded."
        if needs_approval:  # for the reviewer only; never passed to the response model
            details["review"] = {
                "eligibility": data["eligibility"],
                "findings": data["review_reasons"],
                "policy_sources": data["policy_sources"],
            }
        return self._finish(
            request, ResultStatus.DATA_AVAILABLE, summary, details, errors,
            recommendation=recommendation, needs_approval=needs_approval, calls=calls,
        )

    def _policy_sources(self, state: SupportState, reason: str, errors: list[dict[str, str]]) -> list[str]:
        """Labels of the policy passages relevant to this request (empty if unavailable)."""
        if self.deps.retriever is None:
            return []
        query = f"Refund and return policy ({reason.replace('_', ' ').lower()}): {state['user_message']}"
        try:
            documents = self.deps.retriever.retrieve(RetrievalRequest(query=query[:1000]))
        except Exception as exc:  # without policy text nothing is approved automatically
            logger.warning("Policy retrieval failed: %s", type(exc).__name__)
            errors.append(error_entry(self.name, exc))
            return []
        return list(dict.fromkeys(d.source for d in documents))[:20]

    def _finish(
        self,
        request: RefundEvaluationRequest,
        status: ResultStatus,
        summary: str,
        extra: dict[str, Any],
        errors: list[dict[str, str]],
        *,
        recommendation: RefundRecommendation = RefundRecommendation.NONE,
        needs_approval: bool = False,
        missing: list[str] | None = None,
        calls: ToolCalls | None = None,
    ) -> dict[str, Any]:
        details = {
            "evaluation_request": request.model_dump(mode="json"),
            "recommendation": recommendation.value,
            "refund_executed": False,
            **extra,
        }
        result = AgentResult(
            agent=self.name, status=status, summary=summary, details=details,
            verified=status is ResultStatus.DATA_AVAILABLE, missing_information=missing or [],
        )
        return {
            **result_update(result),
            "requires_human_approval": needs_approval,
            "error_messages": errors + (calls.errors if calls else []),
            "tool_log": calls.log if calls else [],
        }
