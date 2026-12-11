"""Supervisor Agent: the only component that decides what runs next.

The decision is rule-based on top of the classification and sentiment signals, so
routing is deterministic, testable and cannot be talked into skipping a safeguard.

First visit: handle immediate cases or build a plan of specialists.
Later visits: run the next planned specialist; when the plan is done, evaluate the
results and either respond or escalate.
"""

from __future__ import annotations

from typing import Any

from app.agents import rules
from app.agents.base import AgentDependencies
from app.schemas.agents import (
    AgentName,
    EscalationPriority,
    FrustrationLevel,
    ResultStatus,
    Route,
    RoutingDecision,
)
from app.schemas.ai import IntentCategory
from app.workflows.state import SupportState


class SupervisorAgent:
    name = AgentName.SUPERVISOR

    def __init__(self, deps: AgentDependencies) -> None:
        self.deps = deps

    def __call__(self, state: SupportState) -> dict[str, Any]:
        steps = state.get("supervisor_steps", 0) + 1
        previous = state.get("supervisor_decision")
        if steps > self.deps.settings.agent_max_supervisor_steps:
            decision = self._escalate("Supervisor step limit reached", EscalationPriority.HIGH)
        elif previous is None:
            decision = self._first_decision(state)
        elif state.get("pending_agents") and not self._policy_search_is_moot(state):
            next_route = Route(state["pending_agents"][0])
            decision = RoutingDecision(route=next_route, plan=previous.get("plan", []),
                                       reason="Continue the specialist plan")
        else:
            decision = self._evaluate(state, previous.get("plan", []))

        pending = (
            decision.plan[1:] if previous is None and decision.plan
            else list(state.get("pending_agents", []))[1:]
        )
        if decision.escalate:
            pending = []
        update: dict[str, Any] = {
            "supervisor_decision": decision.model_dump(mode="json"),
            "selected_agent": decision.route.value,
            "pending_agents": [Route(p).value for p in pending],
            "supervisor_steps": steps,
        }
        if decision.escalate:
            update["escalation_required"] = True
            update["escalation_reason"] = decision.reason
        return update

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _escalate(reason: str, priority: EscalationPriority) -> RoutingDecision:
        return RoutingDecision(route=Route.ESCALATE, reason=reason, escalate=True, priority=priority.value)

    @staticmethod
    def _is_frustrated(state: SupportState) -> bool:
        return (
            state.get("frustration_level") == FrustrationLevel.HIGH.value
            or state.get("anger_level") == "HIGH"
        )

    @staticmethod
    def _policy_search_is_moot(state: SupportState) -> bool:
        """After a refund step whose reply is already fixed, searching for policy text adds nothing."""
        if state.get("pending_agents") != [Route.KNOWLEDGE.value]:
            return False
        if state.get("classified_intent") != IntentCategory.REFUND_REQUEST:
            return False
        return any(
            r.get("agent") == AgentName.REFUND.value
            and (
                state.get("requires_human_approval")
                or r.get("status") == ResultStatus.NEEDS_INFORMATION.value
                or (r.get("details") or {}).get("customer_message")
            )
            for r in state.get("agent_results", [])
        )

    def _first_decision(self, state: SupportState) -> RoutingDecision:
        settings = self.deps.settings
        message = state.get("user_message", "")
        intent = state.get("classified_intent")
        frustrated = self._is_frustrated(state)

        if rules.SAFETY.search(message):
            return self._escalate("Possible product safety incident", EscalationPriority.CRITICAL)
        if rules.HUMAN_REQUEST.search(message):
            priority = EscalationPriority.HIGH if frustrated else EscalationPriority.MEDIUM
            return self._escalate("Customer asked for a human", priority)
        if rules.LEGAL_OR_FRAUD.search(message):
            return self._escalate("Legal or fraud concern raised", EscalationPriority.HIGH)
        if intent is None:
            return self._escalate("The query could not be classified", EscalationPriority.MEDIUM)
        if state.get("failed_turns", 0) >= settings.agent_max_failed_turns:
            return self._escalate("Repeated failed attempts to answer", EscalationPriority.HIGH)

        if rules.GREETING.fullmatch(message):
            return RoutingDecision(route=Route.RESPOND, reason="Greeting only", greeting=True)

        if (state.get("classification_confidence") or 0.0) < settings.agent_confidence_threshold:
            if state.get("clarification_count", 0) >= settings.agent_max_clarifications:
                return self._escalate("Still unclear after repeated clarification", EscalationPriority.MEDIUM)
            return RoutingDecision(route=Route.RESPOND, reason="Query is ambiguous", needs_clarification=True)

        if intent == IntentCategory.ACCOUNT_ISSUE and rules.ACCOUNT_PROTECTED.search(message):
            priority = (
                EscalationPriority.HIGH
                if rules.ACCOUNT_SECURITY_INCIDENT.search(message)
                else EscalationPriority.MEDIUM
            )
            return self._escalate("Account action requires identity verification", priority)

        plan = self._plan(state, intent, message)
        return RoutingDecision(route=plan[0], plan=plan, reason=f"Plan for intent {intent}")

    @staticmethod
    def _plan(state: SupportState, intent: str, message: str) -> list[Route]:
        wants_refund = bool(rules.REFUND_WORDS.search(message))
        # Questions about the customer's own account or tickets need records, not documents.
        if intent in (IntentCategory.ACCOUNT_ISSUE, IntentCategory.GENERAL_QUERY) and (
            (rules.ACCOUNT_DATA.search(message) and not rules.HOW_TO.search(message))
            or (state.get("extracted_entities") or {}).get("ticket_number")
        ):
            return [Route.CUSTOMER]
        if intent == IntentCategory.ORDER_TRACKING:
            plan = [Route.ORDER]
            if rules.PAYMENT_WORDS.search(message):
                plan.append(Route.PAYMENT)
            if wants_refund:
                plan.append(Route.REFUND)
        elif intent == IntentCategory.PAYMENT_ISSUE:
            plan = [Route.PAYMENT] + ([Route.REFUND] if wants_refund else [])
        elif intent == IntentCategory.REFUND_REQUEST:
            plan = [Route.REFUND]
            if rules.PAYMENT_DISPUTE.search(message):
                plan.insert(0, Route.PAYMENT)
            if (state.get("refund_context") or {}).get("eligible") is None:
                plan.append(Route.KNOWLEDGE)  # policy text is needed
        elif intent == IntentCategory.PRODUCT_COMPLAINT:
            plan = [Route.KNOWLEDGE] + ([Route.REFUND] if wants_refund else [])
        else:  # TECHNICAL_SUPPORT, GENERAL_QUERY, non-protected ACCOUNT_ISSUE
            plan = [Route.KNOWLEDGE]
        return plan

    def _evaluate(self, state: SupportState, plan: list[str]) -> RoutingDecision:
        results = state.get("agent_results", [])
        message = state.get("user_message", "")
        statuses = {r["status"] for r in results}
        frustrated = self._is_frustrated(state)

        if ResultStatus.FAILED.value in statuses:
            return self._escalate("A specialist agent failed", EscalationPriority.HIGH)
        if state.get("requires_human_approval"):
            return self._escalate("Refund requires human approval", EscalationPriority.HIGH)
        if any((r.get("details") or {}).get("high_risk") for r in results):
            return self._escalate("High-risk payment or account issue", EscalationPriority.HIGH)
        if Route.PAYMENT.value in plan and rules.PAYMENT_DISPUTE.search(message):
            return self._escalate("Sensitive payment dispute", EscalationPriority.HIGH)

        # Sentiment alone never escalates: the issue must also still be unresolved.
        unresolved = ResultStatus.DATA_AVAILABLE.value not in statuses
        strong_signal = frustrated and (
            state.get("sentiment_recommends_escalation") or state.get("urgency_level") == "HIGH"
        )
        if unresolved and strong_signal:
            return self._escalate("Frustrated customer with an unresolved issue", EscalationPriority.HIGH)
        if state.get("classified_intent") == IntentCategory.PRODUCT_COMPLAINT:
            # A help article does not resolve an urgent complaint (someone may be hurt):
            # only the customer's own records can.
            urgent = state.get("urgency_level") == "HIGH" and not any(
                r["status"] == ResultStatus.DATA_AVAILABLE.value
                and r["agent"] != AgentName.KNOWLEDGE_BASE.value
                for r in results
            )
            if urgent or (unresolved and frustrated):
                return self._escalate("Urgent product complaint without a resolution", EscalationPriority.HIGH)
        not_found = ResultStatus.NO_RELEVANT_DOCUMENTS.value in statuses
        if unresolved and not_found and state.get("unanswered_turns", 0) >= 1:
            return self._escalate("The knowledge base could not answer twice in a row", EscalationPriority.MEDIUM)
        return RoutingDecision(route=Route.RESPOND, plan=plan, reason="Enough information to respond")
