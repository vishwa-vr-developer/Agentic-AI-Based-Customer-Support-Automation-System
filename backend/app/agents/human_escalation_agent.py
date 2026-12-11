"""Human Escalation Agent and the human-in-the-loop review step.

Escalation prepares a case for staff and, with database tools, stores it as a ticket and
escalation request before anything else happens. When approval is required the graph then
pauses in :class:`HumanReviewAgent` using LangGraph's ``interrupt``; it resumes only with a
staff decision. Approval records a decision - it does not execute any refund or payment.
"""

from __future__ import annotations

from typing import Any

from langgraph.types import interrupt
from pydantic import ValidationError

from app.agents.base import AgentDependencies, ToolCalls, error_entry, history_lines
from app.core.exceptions import ConfigurationError, GeminiError
from app.core.prompts import ESCALATION_PROMPT
from app.schemas.ai import IntentCategory
from app.schemas.agents import (
    AgentName,
    CaseStatus,
    EscalationPriority,
    EscalationSummary,
    HumanDecision,
    ResponseStatus,
    ReviewStatus,
)
from app.workflows.state import SupportState

HOLDING_MESSAGE = (
    "Thanks for the details. Your request has been submitted to our support team for review. "
    "No refund or payment change has been made yet. The decision will appear in this conversation."
)
UNRECORDED_HOLDING_MESSAGE = (
    "Thanks for the details. Your request needs a review, but I couldn't log it in our system just now. "
    "Please contact our support team directly. No refund or payment change has been made."
)
_CATEGORIES = {
    IntentCategory.ORDER_TRACKING: "ORDER",
    IntentCategory.PAYMENT_ISSUE: "PAYMENT",
    IntentCategory.REFUND_REQUEST: "REFUND",
    IntentCategory.PRODUCT_COMPLAINT: "PRODUCT",
    IntentCategory.ACCOUNT_ISSUE: "ACCOUNT",
}


def case_request(state: SupportState, case: EscalationSummary) -> dict[str, Any]:
    """The database form of a hand-over, built only from server-side state."""
    results = state.get("agent_results", [])
    refunds = [r.get("details") or {} for r in results if r["agent"] == AgentName.REFUND.value]
    numbers = [d["refund"]["refund_number"] for d in refunds if (d.get("refund") or {}).get("refund_number")]
    context: dict[str, Any] = {
        "intent": state.get("classified_intent"),
        "order_number": (state.get("extracted_entities") or {}).get("order_number"),
        "actions_attempted": case.actions_attempted,
        "required_human_action": case.required_human_action,
        "refund_numbers": numbers,
        "refund_review": next((d["review"] for d in refunds if d.get("review")), None),
    }
    return {
        "customer_id": state["customer_id"],
        "conversation_id": state.get("conversation_id"),
        "idempotency_key": f"{state.get('conversation_id')}:{state.get('turn_id')}",
        "reason": case.reason,
        "priority": case.priority.to_ticket_priority(),
        "category": _CATEGORIES.get(state.get("classified_intent"), "OTHER"),
        "customer_message": state["user_message"],
        "summary": case.conversation_summary,
        "requires_approval": case.requires_approval,
        "refund_numbers": numbers,
        "context": context,
    }


def fallback_summary(state: SupportState) -> str:
    return f"Automatic summary unavailable. Latest customer message: {state.get('user_message', '')[:500]}"


class HumanEscalationAgent:
    name = AgentName.ESCALATION

    def __init__(self, deps: AgentDependencies) -> None:
        self.deps = deps

    def __call__(self, state: SupportState) -> dict[str, Any]:
        reason = state.get("escalation_reason") or "Unresolved customer issue"
        priority = EscalationPriority(
            (state.get("supervisor_decision") or {}).get("priority") or EscalationPriority.MEDIUM.value
        )
        results = state.get("agent_results", [])
        needs_approval = bool(state.get("requires_human_approval"))
        errors: list[dict[str, str]] = []
        summary_text = self._summarise(state, reason, results, errors)

        summary = EscalationSummary(
            customer_query=state["user_message"],
            detected_intent=state.get("classified_intent"),
            customer_sentiment=state.get("customer_sentiment"),
            frustration_level=state.get("frustration_level"),
            conversation_summary=summary_text,
            actions_attempted=[f"{r['agent']}: {r['status']}" for r in results],
            reason=reason,
            priority=priority,
            required_human_action=(
                "Approve or reject the refund request. No refund has been executed."
                if needs_approval
                else "Contact the customer and resolve the case."
            ),
            requires_approval=needs_approval,
        )
        calls = ToolCalls(self.name)
        if self.deps.tools:
            stored = calls.add(self.deps.tools.approvals.open_case(case_request(state, summary)))
            summary.recorded = stored.ok
            if stored.ok:
                summary.escalation_id = stored.data["escalation_id"]
                summary.ticket_number = stored.data["ticket_number"]
        holding = UNRECORDED_HOLDING_MESSAGE if summary.recorded is False else HOLDING_MESSAGE
        update: dict[str, Any] = {
            "escalation": summary.model_dump(mode="json"),
            "escalation_required": True,
            "error_messages": errors + calls.errors,
            "tool_log": calls.log,
        }
        if needs_approval:
            # Committed before the graph pauses, so the customer gets an honest interim reply.
            update.update(
                human_review_status=ReviewStatus.PENDING.value,
                generated_response=holding,
                response_status=ResponseStatus.AWAITING_HUMAN_REVIEW.value,
                conversation_history=[{"role": "assistant", "content": holding}],
            )
        return update


    def _summarise(
        self, state: SupportState, reason: str, results: list[dict[str, Any]], errors: list[dict[str, str]]
    ) -> str:
        if state.get("model_unavailable"):
            return fallback_summary(state)
        try:
            return self.deps.gemini.generate_with_context(
                state["user_message"],
                {
                    "conversation_history": history_lines(
                        state, limit=self.deps.settings.agent_history_limit
                    ),
                    "specialist_results": [
                        {"summary": r["summary"], "verified": r["verified"]} for r in results
                    ],
                    "escalation_reason": reason,
                },
                system_instruction=ESCALATION_PROMPT.system_instruction(),
            ).text
        except (GeminiError, ConfigurationError) as exc:
            errors.append(error_entry(self.name, exc))
            return fallback_summary(state)


class HumanReviewAgent:
    name = AgentName.HUMAN_REVIEW

    def __init__(self, deps: AgentDependencies) -> None:
        self.deps = deps

    def __call__(self, state: SupportState) -> dict[str, Any]:
        # Execution stops here until resumed with Command(resume=<HumanDecision>).
        payload = interrupt(
            {
                "type": "human_approval",
                "action": "refund_request",
                "conversation_id": state.get("conversation_id"),
                "case": state.get("escalation"),
            }
        )
        errors: list[dict[str, str]] = []
        try:
            decision = HumanDecision.model_validate(payload)
            if not decision.is_staff:
                raise ValueError("reviewer is not support staff")
            approved = decision.approved
            record: dict[str, Any] = decision.model_dump(mode="json")
        except (ValidationError, ValueError) as exc:
            approved, record = False, {"approved": False, "notes": "invalid or unauthorised decision"}
            errors.append(error_entry(self.name, exc))
        case = dict(state.get("escalation") or {})
        case["status"] = (CaseStatus.IN_PROGRESS if approved else CaseStatus.RESOLVED).value
        return {
            "human_review_status": (ReviewStatus.APPROVED if approved else ReviewStatus.REJECTED).value,
            "human_review": record,
            "escalation": case,
            "error_messages": errors,
        }
