"""Node construction: every agent is wrapped with tracing and failure containment."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from langgraph.errors import GraphBubbleUp

from app.agents.base import AgentDependencies, error_entry
from app.agents.customer_agent import CustomerAgent
from app.agents.human_escalation_agent import (
    HOLDING_MESSAGE,
    HumanEscalationAgent,
    HumanReviewAgent,
    fallback_summary,
)
from app.agents.knowledge_base_agent import KnowledgeBaseAgent
from app.agents.order_agent import OrderAgent
from app.agents.payment_agent import PaymentAgent
from app.agents.query_classification_agent import QueryClassificationAgent
from app.agents.refund_agent import RefundAgent
from app.agents.response_generation_agent import FAILURE_MESSAGE, ResponseGenerationAgent
from app.agents.sentiment_agent import SentimentAgent
from app.agents.supervisor_agent import SupervisorAgent
from app.schemas.agents import (
    AgentName,
    AgentResult,
    EscalationPriority,
    EscalationSummary,
    ResponseStatus,
    ResultStatus,
    ReviewStatus,
    Route,
    RoutingDecision,
)
from app.workflows.edges import SPECIALISTS
from app.workflows.state import SupportState

logger = logging.getLogger(__name__)

Node = Callable[[SupportState], dict[str, Any]]

AGENT_CLASSES = (
    QueryClassificationAgent,
    SentimentAgent,
    SupervisorAgent,
    CustomerAgent,
    OrderAgent,
    PaymentAgent,
    RefundAgent,
    KnowledgeBaseAgent,
    HumanEscalationAgent,
    HumanReviewAgent,
    ResponseGenerationAgent,
)


def _fallback(name: AgentName, state: SupportState) -> dict[str, Any]:
    """Safe state update when an agent crashes unexpectedly."""
    if name is AgentName.CLASSIFICATION:
        return {"classified_intent": None, "classification_confidence": 0.0}
    if name is AgentName.SUPERVISOR:
        decision = RoutingDecision(
            route=Route.ESCALATE, reason="Supervisor failure", escalate=True,
            priority=EscalationPriority.HIGH.value,
        )
        return {
            "supervisor_decision": decision.model_dump(mode="json"),
            "selected_agent": Route.ESCALATE.value,
            "pending_agents": [],
            "escalation_required": True,
            "escalation_reason": decision.reason,
        }
    if name in SPECIALISTS:
        result = AgentResult(agent=name, status=ResultStatus.FAILED, summary="The specialist step failed.")
        return {"agent_results": [result.model_dump(mode="json")]}
    if name is AgentName.ESCALATION:
        needs_approval = bool(state.get("requires_human_approval"))
        summary = EscalationSummary(
            customer_query=state.get("user_message", ""),
            conversation_summary=fallback_summary(state),
            reason=state.get("escalation_reason") or "Escalation step failed",
            priority=EscalationPriority.HIGH,
            required_human_action="Review the case manually.",
            requires_approval=needs_approval,
        )
        update: dict[str, Any] = {"escalation": summary.model_dump(mode="json"), "escalation_required": True}
        if needs_approval:  # the approval gate stays closed even when this step fails
            update.update(
                human_review_status=ReviewStatus.PENDING.value,
                generated_response=HOLDING_MESSAGE,
                response_status=ResponseStatus.AWAITING_HUMAN_REVIEW.value,
            )
        return update
    if name is AgentName.HUMAN_REVIEW:
        # The staff decision was stored before the graph resumed. Report neither outcome here:
        # a wrong guess would contradict the record. The customer gets the hand-over message.
        return {"human_review_status": ReviewStatus.PENDING.value}
    if name is AgentName.RESPONSE:
        return {
            "generated_response": FAILURE_MESSAGE,
            "response_status": ResponseStatus.FAILED.value,
            "failed_turns": state.get("failed_turns", 0) + 1,
        }
    return {}


def _decision_summary(name: AgentName, update: dict[str, Any]) -> str:
    """Short metadata for the trace. Never includes message text or customer data."""
    if name is AgentName.CLASSIFICATION:
        return f"intent={update.get('classified_intent')} confidence={update.get('classification_confidence')}"
    if name is AgentName.SENTIMENT:
        return f"sentiment={update.get('customer_sentiment')} frustration={update.get('frustration_level')}"
    if name is AgentName.SUPERVISOR:
        decision = update.get("supervisor_decision") or {}
        return f"route={decision.get('route')} plan={decision.get('plan')} reason={decision.get('reason')}"
    if update.get("agent_results"):
        return f"status={update['agent_results'][0]['status']}"
    if name is AgentName.ESCALATION:
        case = update.get("escalation") or {}
        return f"priority={case.get('priority')} approval={case.get('requires_approval')}"
    if name is AgentName.HUMAN_REVIEW:
        return f"review={update.get('human_review_status')}"
    if name is AgentName.RESPONSE:
        return f"response_status={update.get('response_status')}"
    return ""


def traced(name: AgentName, agent: Node) -> Node:
    def node(state: SupportState) -> dict[str, Any]:
        started_at = datetime.now(UTC).isoformat()
        started = time.perf_counter()
        try:
            update = dict(agent(state) or {})
            failed = bool(update.get("error_messages"))
        except GraphBubbleUp:
            raise  # interrupt() and other LangGraph control flow must propagate
        except Exception as exc:
            logger.error("Agent %s failed: %s", name.value, type(exc).__name__)
            update = _fallback(name, state)
            update["error_messages"] = [error_entry(name, exc)]
            failed = True
        errors = update.get("error_messages") or []
        tools = update.pop("tool_log", [])  # recorded in the trace, not a state channel
        update["execution_trace"] = [
            {
                "turn_id": state.get("turn_id"),
                "agent": name.value,
                "status": "FAILED" if failed else "SUCCESS",
                "started_at": started_at,
                "duration_ms": int((time.perf_counter() - started) * 1000),
                "decision": _decision_summary(name, update),
                "error": errors[0]["type"] if errors else None,
                "tools": tools,
            }
        ]
        logger.info("agent=%s status=%s %s", name.value, "FAILED" if failed else "SUCCESS",
                    update["execution_trace"][0]["decision"])
        return update

    return node


def build_nodes(deps: AgentDependencies) -> dict[str, Node]:
    return {cls.name.value: traced(cls.name, cls(deps)) for cls in AGENT_CLASSES}
