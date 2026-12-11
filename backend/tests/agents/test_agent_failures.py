"""Any agent may crash: the turn still ends safely and says nothing that is not recorded."""

from __future__ import annotations

import uuid

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agents.response_generation_agent import APPROVED_MESSAGE, REJECTED_MESSAGE
from app.models import Refund, RefundStatus, UserRole
from app.schemas.agents import AgentName, HumanDecision, ResponseStatus
from app.services.agent_service import AgentService
from app.workflows import nodes
from tests.fixtures.agent_fakes import FakeBrain, classification, make_deps

SPECIALIST_CASES = {
    AgentName.CUSTOMER: ("ACCOUNT_ISSUE", "Show me my support tickets"),
    AgentName.ORDER: ("ORDER_TRACKING", "Where is my order?"),
    AgentName.PAYMENT: ("PAYMENT_ISSUE", "My payment failed"),
    AgentName.REFUND: ("REFUND_REQUEST", "I want a refund"),
    AgentName.KNOWLEDGE: ("GENERAL_QUERY", "What is your return policy?"),
}
CASES = {
    AgentName.CLASSIFICATION: ("GENERAL_QUERY", "Hello"),
    AgentName.SENTIMENT: ("GENERAL_QUERY", "Hello"),
    AgentName.SUPERVISOR: ("GENERAL_QUERY", "Hello"),
    AgentName.ESCALATION: ("GENERAL_QUERY", "I want a real person"),
    AgentName.RESPONSE: ("GENERAL_QUERY", "Hello"),
    **SPECIALIST_CASES,
}


def _crash(monkeypatch, target: AgentName) -> None:
    classes = {agent.name: agent for agent in nodes.AGENT_CLASSES}

    def broken(self, state):
        raise RuntimeError("internal detail that must not leak")

    monkeypatch.setattr(classes[target], "__call__", broken)


@pytest.mark.parametrize("target", CASES, ids=lambda name: name.value)
def test_a_crashing_agent_gives_a_safe_end_state(shop, monkeypatch, target: AgentName) -> None:
    intent, message = CASES[target]
    deps = make_deps(FakeBrain(classification=classification(intent)))
    deps.tools = shop.tools
    _crash(monkeypatch, target)
    service = AgentService(deps, InMemorySaver())
    conversation = uuid.uuid4()

    response = service.process_customer_message(
        conversation_id=conversation, customer_id=shop.customer.id, message=message
    )

    assert response.response and "internal detail" not in response.response
    assert response.status is not ResponseStatus.REVIEW_COMPLETED
    state = service.get_conversation_state(conversation, requester_role=UserRole.ADMIN)
    assert any(e["agent"] == target.value and e["status"] == "FAILED" for e in state["execution_trace"])
    if target in SPECIALIST_CASES:
        assert response.escalated


def test_a_crash_in_the_review_step_does_not_contradict_the_staff_decision(shop, monkeypatch) -> None:
    order = shop.order()
    deps = make_deps(FakeBrain(classification=classification("REFUND_REQUEST", order_number=order.order_number)))
    deps.tools = shop.tools
    service = AgentService(deps, InMemorySaver())
    conversation = uuid.uuid4()
    service.process_customer_message(
        conversation_id=conversation, customer_id=shop.customer.id,
        message=f"I want a refund for {order.order_number}",
    )
    _crash(monkeypatch, AgentName.HUMAN_REVIEW)
    service = AgentService(deps, service._checkpointer)  # the graph is rebuilt around the broken agent

    response = service.resume_human_review(conversation, HumanDecision(
        approved=True, reviewer_id=shop.agent.id, reviewer_role=UserRole.SUPPORT_AGENT, notes="ok",
    ))

    assert [r.status for r in shop.query(Refund)] == [RefundStatus.APPROVED]  # what staff decided
    assert response.response not in (APPROVED_MESSAGE, REJECTED_MESSAGE)
    assert "internal detail" not in response.response
