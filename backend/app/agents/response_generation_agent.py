"""Response Generation Agent: writes the single customer-facing reply of a turn.

Fixed templates are used wherever a model could only add risk (review outcomes,
escalations, clarification, "nothing was looked up"). The Phase 3 response service is
used when there is something to explain. Without a retrieved passage or verified data,
no model is asked about company policy.
"""

from __future__ import annotations

from typing import Any

from app.agents.base import AgentDependencies, error_entry
from app.core.exceptions import ConfigurationError, GeminiError
from app.rag.schemas import NOT_FOUND_MESSAGE, UNAVAILABLE_ANSWER
from app.schemas.agents import (
    AgentName,
    FrustrationLevel,
    ResponseStatus,
    ResultStatus,
    ReviewStatus,
    Route,
)
from app.schemas.ai import (
    KnowledgeSnippet,
    ResponseContext,
    ResponseDomain,
    SpecialistResult,
)
from app.workflows.state import SupportState

APPROVED_MESSAGE = (
    "Our team has reviewed your refund request and approved it. This confirms the approval only: "
    "the refund transaction has not been processed yet. You can check its status under My Refunds."
)
REJECTED_MESSAGE = (
    "Our team has reviewed your refund request and it was not approved. "
    "No money has been moved. Please reply if you would like us to explain or look again."
)
ESCALATED_MESSAGE = (
    "I'm passing this to our support team so a person can help you. "
    "You can check its progress under My Support Tickets."
)
UNRECORDED_ESCALATION_MESSAGE = (
    "I couldn't log your request in our system just now. Please contact our support team directly "
    "so a person can help you."
)
GREETING_MESSAGE = "Hello! How can I help you with your orders, payments, refunds or our policies?"
RECORD_NOT_FOUND_MESSAGE = (
    "I couldn't find a matching record on your account. Please check the number and send it again, "
    "or ask to speak with our support team."
)
SAFETY_ADVICE = " If the product is hot, smoking or damaged, stop using it and keep it away from anything flammable."
FAILURE_MESSAGE = (
    "I'm sorry, I couldn't prepare a reliable answer just now. Please try again shortly, "
    "or ask to speak with our support team."
)

_VERIFIED_KEYS = ("order", "orders", "payment", "refund", "refunds", "customer", "tickets")
_DOMAINS = {
    Route.ORDER.value: ResponseDomain.ORDER,
    Route.PAYMENT.value: ResponseDomain.PAYMENT,
    Route.REFUND.value: ResponseDomain.REFUND,
    Route.KNOWLEDGE.value: ResponseDomain.KNOWLEDGE,
}
_NO_DOCUMENTS = {ResultStatus.NO_RELEVANT_DOCUMENTS.value, ResultStatus.RETRIEVAL_UNAVAILABLE.value}
_NOTHING_RETRIEVED = _NO_DOCUMENTS | {ResultStatus.LOOKUP_PENDING.value}


class ResponseGenerationAgent:
    name = AgentName.RESPONSE

    def __init__(self, deps: AgentDependencies) -> None:
        self.deps = deps

    def __call__(self, state: SupportState) -> dict[str, Any]:
        review = state.get("human_review_status")
        decision = state.get("supervisor_decision") or {}
        results = state.get("agent_results", [])
        statuses = {r["status"] for r in results}

        if review in (ReviewStatus.APPROVED.value, ReviewStatus.REJECTED.value):
            text = APPROVED_MESSAGE if review == ReviewStatus.APPROVED.value else REJECTED_MESSAGE
            return self._finish(state, text, ResponseStatus.REVIEW_COMPLETED)
        if state.get("escalation"):
            case = state["escalation"]
            if case.get("recorded") is False:
                text = self._empathy(state) + UNRECORDED_ESCALATION_MESSAGE
            else:
                text = self._empathy(state) + ESCALATED_MESSAGE
                if case.get("ticket_number"):
                    text += f" Your reference is {case['ticket_number']}."
            if state["escalation"].get("priority") == "CRITICAL":
                text += SAFETY_ADVICE
            return self._finish(state, text, ResponseStatus.ESCALATED)
        if decision.get("greeting"):
            return self._finish(state, GREETING_MESSAGE, ResponseStatus.ANSWERED)
        if decision.get("needs_clarification"):
            return self._finish(state, self._clarification(state), ResponseStatus.CLARIFICATION_NEEDED)
        if statuses == {ResultStatus.NEEDS_INFORMATION.value}:
            missing = sorted({m for r in results for m in r["missing_information"]})
            text = f"{self._empathy(state)}To help with this, please share your {' and '.join(missing)}."
            return self._finish(state, text, ResponseStatus.CLARIFICATION_NEEDED)
        if statuses == {ResultStatus.NOT_FOUND.value}:
            return self._finish(state, self._empathy(state) + RECORD_NOT_FOUND_MESSAGE, ResponseStatus.ANSWERED)
        # Refund outcomes are worded by code, never by the model.
        outcome = next(
            (r["details"]["customer_message"] for r in results if (r.get("details") or {}).get("customer_message")),
            None,
        )
        if outcome:
            return self._finish(state, self._empathy(state) + outcome, ResponseStatus.ANSWERED)
        if ResultStatus.LOOKUP_PENDING.value in statuses and statuses <= _NOTHING_RETRIEVED:
            text = (
                f"{self._empathy(state)}I've noted your request, but I can't access live order, payment "
                "or refund records yet, so I can't confirm any status. You can ask to speak with our "
                "support team to have it checked."
            )
            return self._finish(state, text, ResponseStatus.ANSWERED)
        if statuses and statuses <= _NO_DOCUMENTS and not state.get("retrieved_documents"):
            found_nothing = ResultStatus.NO_RELEVANT_DOCUMENTS.value in statuses
            text = self._empathy(state) + (NOT_FOUND_MESSAGE if found_nothing else UNAVAILABLE_ANSWER)
            return self._finish(state, text, ResponseStatus.ANSWERED, unanswered=True)
        return self._generate(state, results)

    # ------------------------------------------------------------ helpers
    def _generate(self, state: SupportState, results: list[dict[str, Any]]) -> dict[str, Any]:
        plan = (state.get("supervisor_decision") or {}).get("plan") or []
        domain = _DOMAINS.get(plan[0], ResponseDomain.GENERAL) if plan else ResponseDomain.GENERAL
        verified = {
            r["agent"]: {k: v for k, v in r["details"].items() if k in _VERIFIED_KEYS}
            for r in results
            if r["verified"]
        }
        missing = [m for r in results for m in r["missing_information"]]
        missing += [r["summary"] for r in results if r["status"] != ResultStatus.DATA_AVAILABLE.value]
        context = ResponseContext(
            verified_data=verified,
            knowledge=[
                KnowledgeSnippet(source=d["source"], content=d["content"])
                for d in state.get("retrieved_documents", [])
            ],
            specialist_results=[
                SpecialistResult(summary=r["summary"], verified=r["verified"]) for r in results
            ],
            missing_information=missing,
            tone_guidance=(
                "The customer appears frustrated; acknowledge that briefly and sincerely."
                if self._empathy(state)
                else None
            ),
        )
        try:
            reply = self.deps.responses.generate(state["user_message"], context, domain=domain)
        except (GeminiError, ConfigurationError) as exc:
            update = self._finish(state, FAILURE_MESSAGE, ResponseStatus.FAILED)
            update["error_messages"] = [error_entry(self.name, exc)]
            return update
        has_verified_data = any(r["verified"] for r in results)
        return self._finish(
            state, reply.reply, ResponseStatus.ANSWERED,
            sources=reply.used_sources, next_steps=reply.next_steps,
            unanswered=reply.information_missing and not has_verified_data,
        )

    @staticmethod
    def _empathy(state: SupportState) -> str:
        upset = (
            state.get("frustration_level") == FrustrationLevel.HIGH.value
            or state.get("customer_sentiment") == "NEGATIVE"
        )
        return "I'm sorry for the trouble. " if upset else ""

    def _clarification(self, state: SupportState) -> str:
        # Model-suggested items are short labels; anything long or odd is not echoed.
        items = [m for m in state.get("missing_information", []) if 0 < len(m) <= 60][:3]
        ask = f" It would help to know: {'; '.join(items)}." if items else ""
        return f"{self._empathy(state)}I want to make sure I help with the right thing. Could you tell me a bit more?{ask}"

    @staticmethod
    def _finish(
        state: SupportState,
        text: str,
        status: ResponseStatus,
        *,
        sources: list[str] | None = None,
        next_steps: list[str] | None = None,
        unanswered: bool = False,
    ) -> dict[str, Any]:
        clarifying = status is ResponseStatus.CLARIFICATION_NEEDED
        failed = status is ResponseStatus.FAILED
        return {
            "generated_response": text,
            "response_status": status.value,
            "response_sources": sources or [],
            "next_steps": next_steps or [],
            "conversation_history": [{"role": "assistant", "content": text}],
            "clarification_count": state.get("clarification_count", 0) + 1 if clarifying else 0,
            "failed_turns": state.get("failed_turns", 0) + 1 if failed else 0,
            "unanswered_turns": state.get("unanswered_turns", 0) + 1 if unanswered else 0,
        }
