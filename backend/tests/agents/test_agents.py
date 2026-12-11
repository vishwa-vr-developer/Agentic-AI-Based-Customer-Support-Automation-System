"""Unit tests for each of the nine agents (Gemini mocked)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.agents.human_escalation_agent import HOLDING_MESSAGE, HumanEscalationAgent
from app.agents.knowledge_base_agent import KnowledgeBaseAgent
from app.agents.order_agent import OrderAgent
from app.agents.payment_agent import PaymentAgent
from app.agents.query_classification_agent import QueryClassificationAgent
from app.agents.refund_agent import RefundAgent
from app.agents.response_generation_agent import (
    APPROVED_MESSAGE,
    FAILURE_MESSAGE,
    SAFETY_ADVICE,
    ResponseGenerationAgent,
)
from app.agents.sentiment_agent import SentimentAgent
from app.agents.supervisor_agent import SupervisorAgent
from app.schemas.agents import RetrievedDocument
from app.workflows.state import SupportState, new_turn
from tests.fixtures import ai_fakes
from tests.fixtures.agent_fakes import (
    CUSTOMER,
    OTHER_CUSTOMER,
    FakeBrain,
    classification,
    make_deps,
    reply,
    sentiment,
)


def make_state(message: str = "Hello", **fields: Any) -> SupportState:
    context_keys = ("order_context", "payment_context", "refund_context", "retrieved_documents")
    contexts = {k: fields.pop(k) for k in context_keys if k in fields}
    state = new_turn(
        conversation_id=uuid.uuid4(), customer_id=CUSTOMER, message=message, **contexts
    )
    state["agent_results"] = []
    state["error_messages"] = []
    state.update(fields)  # type: ignore[typeddict-item]
    return state


def run(agent_class: type, state: SupportState, brain: FakeBrain | None = None, **deps: Any) -> dict[str, Any]:
    return agent_class(make_deps(brain or FakeBrain(), **deps))(state)


def result_of(update: dict[str, Any]) -> dict[str, Any]:
    return update["agent_results"][0]


# ------------------------------------------------------------ classification
def test_classification_returns_intent_and_grounded_entities():
    brain = FakeBrain(classification=classification("ORDER_TRACKING", order_number="ORD-1001"))
    update = run(QueryClassificationAgent, make_state("Where is ORD-1001?"), brain)
    assert update["classified_intent"] == "ORDER_TRACKING"
    assert update["classification_confidence"] == 0.95
    assert update["extracted_entities"] == {"order_number": "ORD-1001"}


def test_classification_failure_does_not_guess():
    brain = FakeBrain(classification=ai_fakes.api_error(400))
    update = run(QueryClassificationAgent, make_state(), brain)
    assert update["classified_intent"] is None
    assert update["classification_confidence"] == 0.0
    assert update["error_messages"][0]["agent"] == "query_classification"


def test_classification_invalid_output_is_an_error():
    update = run(QueryClassificationAgent, make_state(), FakeBrain(classification="not json"))
    assert update["classified_intent"] is None
    assert update["error_messages"][0]["type"] == "GeminiResponseValidationError"


# ----------------------------------------------------------------- sentiment
def test_sentiment_maps_frustration_levels():
    brain = FakeBrain(sentiment=sentiment("NEGATIVE", "HIGH", "HIGH", True))
    update = run(SentimentAgent, make_state(), brain)
    assert update["customer_sentiment"] == "NEGATIVE"
    assert update["frustration_level"] == "HIGH_FRUSTRATION"
    assert update["urgency_level"] == "HIGH"
    assert update["sentiment_recommends_escalation"] is True


def test_sentiment_failure_is_non_fatal():
    update = run(SentimentAgent, make_state(), FakeBrain(sentiment=ai_fakes.api_error(400)))
    assert set(update) == {"error_messages"}


# ---------------------------------------------------------------- supervisor
@pytest.mark.parametrize(
    ("intent", "message", "expected_plan"),
    [
        ("ORDER_TRACKING", "Where is my parcel?", ["order"]),
        ("ORDER_TRACKING", "Where is my parcel? I was charged and want a refund", ["order", "payment", "refund"]),
        ("PAYMENT_ISSUE", "My payment failed", ["payment"]),
        ("REFUND_REQUEST", "I want a refund", ["refund", "knowledge_base"]),
        ("REFUND_REQUEST", "I was charged twice, refund one", ["payment", "refund", "knowledge_base"]),
        ("PRODUCT_COMPLAINT", "The lamp is flimsy", ["knowledge_base"]),
        ("TECHNICAL_SUPPORT", "The app crashes", ["knowledge_base"]),
        ("GENERAL_QUERY", "What are your opening hours?", ["knowledge_base"]),
        ("ACCOUNT_ISSUE", "How do I add a second address?", ["knowledge_base"]),
        ("ACCOUNT_ISSUE", "How do I edit my profile?", ["knowledge_base"]),
        ("ACCOUNT_ISSUE", "What is the status of my account?", ["customer"]),
        ("GENERAL_QUERY", "Any update on my support ticket?", ["customer"]),
    ],
)
def test_supervisor_plans_by_intent(intent, message, expected_plan):
    state = make_state(message, classified_intent=intent, classification_confidence=0.9)
    update = run(SupervisorAgent, state)
    assert update["supervisor_decision"]["plan"] == expected_plan
    assert update["selected_agent"] == expected_plan[0]
    assert update["pending_agents"] == expected_plan[1:]


@pytest.mark.parametrize(
    ("message", "intent", "priority"),
    [
        ("The charger caught fire", "PRODUCT_COMPLAINT", "CRITICAL"),
        ("Let me talk to a human", "GENERAL_QUERY", "MEDIUM"),
        ("I will take legal action", "GENERAL_QUERY", "HIGH"),
        ("Someone hacked my account", "ACCOUNT_ISSUE", "HIGH"),
        ("I forgot my password", "ACCOUNT_ISSUE", "MEDIUM"),
        ("Anything", None, "MEDIUM"),
    ],
)
def test_supervisor_immediate_escalations(message, intent, priority):
    state = make_state(message, classified_intent=intent, classification_confidence=0.9)
    update = run(SupervisorAgent, state)
    assert update["selected_agent"] == "human_escalation"
    assert update["escalation_required"] is True
    assert update["supervisor_decision"]["priority"] == priority


def test_supervisor_asks_for_clarification_then_gives_up_to_a_human():
    fields = {"classified_intent": "GENERAL_QUERY", "classification_confidence": 0.3}
    first = run(SupervisorAgent, make_state("it is broken thing", **fields))
    assert first["selected_agent"] == "response_generation"
    assert first["supervisor_decision"]["needs_clarification"] is True

    later = run(SupervisorAgent, make_state("that thing", clarification_count=2, **fields))
    assert later["selected_agent"] == "human_escalation"


def test_supervisor_step_limit_stops_loops():
    state = make_state(supervisor_steps=8, supervisor_decision={"plan": []}, pending_agents=["order"])
    update = run(SupervisorAgent, state)
    assert update["selected_agent"] == "human_escalation"
    assert update["pending_agents"] == []


def test_supervisor_does_not_escalate_a_frustrated_customer_whose_issue_is_answered():
    state = make_state(
        supervisor_decision={"plan": ["order"]},
        supervisor_steps=1,
        frustration_level="HIGH_FRUSTRATION",
        urgency_level="HIGH",
        sentiment_recommends_escalation=True,
        agent_results=[{"agent": "order", "status": "DATA_AVAILABLE"}],
    )
    assert run(SupervisorAgent, state)["selected_agent"] == "response_generation"


# --------------------------------------------------------------------- order
def test_order_needs_an_order_number():
    result = result_of(run(OrderAgent, make_state("Where is my order?")))
    assert result["status"] == "NEEDS_INFORMATION"
    assert result["missing_information"] == ["order number"]


def test_order_prepares_a_lookup_without_inventing_a_status():
    state = make_state("Where is ORD-1001?", extracted_entities={"order_number": "ORD-1001"})
    result = result_of(run(OrderAgent, state))
    assert result["status"] == "LOOKUP_PENDING"
    assert result["verified"] is False
    assert result["details"]["lookup_request"]["operation"] == "TRACKING"
    assert "order" not in result["details"]


def test_order_uses_verified_data_of_this_customer_only():
    mine = {"customer_id": str(CUSTOMER), "order_number": "ORD-1001", "status": "SHIPPED"}
    result = result_of(run(OrderAgent, make_state(order_context=mine)))
    assert result["status"] == "DATA_AVAILABLE" and result["verified"] is True
    assert result["details"]["order"]["status"] == "SHIPPED"

    theirs = {**mine, "customer_id": str(OTHER_CUSTOMER)}
    update = run(OrderAgent, make_state(order_context=theirs))
    assert "order" not in result_of(update)["details"]
    assert update["error_messages"][0]["type"] == "OwnershipMismatch"


# ------------------------------------------------------------------- payment
def test_payment_never_confirms_without_data():
    state = make_state("Did my payment fail?", extracted_entities={"order_number": "ORD-1"})
    result = result_of(run(PaymentAgent, state))
    assert result["status"] == "LOOKUP_PENDING"
    assert result["verified"] is False
    assert result["details"]["lookup_request"]["operation"] == "FAILURE_INVESTIGATION"


def test_payment_flags_disputes_and_strips_card_data():
    context = {"order_number": "ORD-1", "status": "PAID", "card_number": "x", "cvv": "x"}
    result = result_of(run(PaymentAgent, make_state("I was charged twice", payment_context=context)))
    assert result["details"]["is_dispute"] is True
    assert result["details"]["payment"] == {"order_number": "ORD-1", "status": "PAID"}


# -------------------------------------------------------------------- refund
@pytest.mark.parametrize(
    ("eligible", "recommendation", "needs_approval"),
    [
        (True, "ELIGIBLE_PENDING_APPROVAL", True),
        (False, "NOT_ELIGIBLE", False),
        (None, "MANUAL_REVIEW", True),
    ],
)
def test_refund_recommends_but_never_executes(eligible, recommendation, needs_approval):
    context = {"order_number": "ORD-1", "eligible": eligible}
    update = run(RefundAgent, make_state("I want a refund", refund_context=context))
    details = result_of(update)["details"]
    assert details["recommendation"] == recommendation
    assert details["refund_executed"] is False
    assert update["requires_human_approval"] is needs_approval


def test_refund_status_question_needs_no_approval():
    state = make_state("Where is my refund?", extracted_entities={"order_number": "ORD-1"})
    update = run(RefundAgent, state)
    assert update["requires_human_approval"] is False
    assert result_of(update)["status"] == "LOOKUP_PENDING"


def test_refund_without_order_asks_for_it():
    update = run(RefundAgent, make_state("I want my money back"))
    assert result_of(update)["status"] == "NEEDS_INFORMATION"
    assert update["requires_human_approval"] is False


# ------------------------------------------------------------ knowledge base
def test_knowledge_agent_reports_missing_retrieval():
    update = run(KnowledgeBaseAgent, make_state("What is the return window?"))
    assert result_of(update)["status"] == "RETRIEVAL_UNAVAILABLE"
    assert update["retrieved_documents"] == []
    assert update["knowledge_context"]["request"]["query"] == "What is the return window?"


def test_knowledge_agent_keeps_source_references():
    class Retriever:
        def retrieve(self, request):
            return [RetrievedDocument(source="Returns, p.1", content="Text", similarity=0.8)]

    update = run(KnowledgeBaseAgent, make_state(), retriever=Retriever())
    assert result_of(update)["status"] == "DATA_AVAILABLE"
    assert update["knowledge_context"]["sources"] == ["Returns, p.1"]


@pytest.mark.parametrize(("outcome", "status"), [([], "NO_RELEVANT_DOCUMENTS"), (OSError("down"), "FAILED")])
def test_knowledge_agent_handles_empty_and_broken_retrieval(outcome, status):
    class Retriever:
        def retrieve(self, request):
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    update = run(KnowledgeBaseAgent, make_state(), retriever=Retriever())
    assert result_of(update)["status"] == status


# ---------------------------------------------------------------- escalation
def escalation_state(**fields: Any) -> SupportState:
    return make_state(
        "I want a refund",
        classified_intent="REFUND_REQUEST",
        escalation_reason="Refund requires human approval",
        supervisor_decision={"priority": "HIGH"},
        **fields,
    )


def test_escalation_builds_a_structured_case():
    update = run(HumanEscalationAgent, escalation_state())
    case = update["escalation"]
    assert case["priority"] == "HIGH" and case["status"] == "PENDING"
    assert case["detected_intent"] == "REFUND_REQUEST"
    assert case["conversation_summary"] == "Issue: test case"
    assert "human_review_status" not in update


def test_escalation_with_approval_holds_the_reply():
    update = run(HumanEscalationAgent, escalation_state(requires_human_approval=True))
    assert update["human_review_status"] == "PENDING"
    assert update["generated_response"] == HOLDING_MESSAGE
    assert update["response_status"] == "AWAITING_HUMAN_REVIEW"


def test_escalation_survives_a_model_failure():
    brain = FakeBrain(summary=ai_fakes.api_error(400))
    update = run(HumanEscalationAgent, escalation_state(), brain)
    assert "Automatic summary unavailable" in update["escalation"]["conversation_summary"]
    assert update["error_messages"]


# ------------------------------------------------------- response generation
def test_response_uses_the_model_when_there_is_data():
    brain = FakeBrain(reply=reply("Returns take 30 days.", sources=("Returns, p.1", "made up")))
    state = make_state(
        retrieved_documents=[{"source": "Returns, p.1", "content": "30 days"}],
        agent_results=[{"agent": "knowledge_base", "status": "DATA_AVAILABLE", "verified": False,
                        "summary": "ok", "missing_information": [], "details": {}}],
        supervisor_decision={"plan": ["knowledge_base"]},
    )
    update = run(ResponseGenerationAgent, state, brain)
    assert update["generated_response"] == "Returns take 30 days."
    assert update["response_sources"] == ["Returns, p.1"]
    assert update["response_status"] == "ANSWERED"


def test_response_approval_is_not_reported_as_a_processed_refund():
    brain = FakeBrain()
    update = run(ResponseGenerationAgent, make_state(human_review_status="APPROVED"), brain)
    assert update["generated_response"] == APPROVED_MESSAGE
    assert "has not been processed" in update["generated_response"]
    assert brain.calls == []


def test_response_adds_safety_advice_for_critical_cases():
    state = make_state(escalation={"priority": "CRITICAL"})
    assert run(ResponseGenerationAgent, state)["generated_response"].endswith(SAFETY_ADVICE)


def test_response_failure_is_safe_and_counted():
    update = run(ResponseGenerationAgent, make_state(), FakeBrain(reply=ai_fakes.api_error(400)))
    assert update["generated_response"] == FAILURE_MESSAGE
    assert update["response_status"] == "FAILED"
    assert update["failed_turns"] == 1
