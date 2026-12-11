"""Greeting replies and removal of promises to contact the customer."""

import pytest

from app.agents import rules
from app.agents.response_generation_agent import GREETING_MESSAGE, ResponseGenerationAgent
from app.agents.supervisor_agent import SupervisorAgent
from app.core import output_guard
from tests.agents.test_agents import make_state, run
from tests.fixtures.agent_fakes import FakeBrain


@pytest.mark.parametrize("message", ["hi", "Hii!", "hello there", "Hey", "Good morning.", "vanakkam"])
def test_greeting_only_messages_match(message):
    assert rules.GREETING.fullmatch(message)


@pytest.mark.parametrize("message", ["hi, where is my order?", "hello I want a refund", "history", "ok"])
def test_messages_with_a_request_are_not_greetings(message):
    assert not rules.GREETING.fullmatch(message)


@pytest.mark.parametrize(
    ("draft", "expected"),
    [
        ("We will continue to process your order and update you once tracking details become available.", ""),
        ("Your order is processing, and we will email you when it ships.", "Your order is processing."),
        ("It is processing. Once it ships, we'll notify you.", "It is processing."),
        ("You will receive an email with the details.", ""),
        ("Our team will review your request.", "Our team will review your request."),
        ("We will update your address after verification.", "We will update your address after verification."),
        ("You can contact our support team.", "You can contact our support team."),
    ],
)
def test_contact_promises_are_removed(draft, expected):
    assert output_guard.without_contact_promises(draft) == expected


def test_a_greeting_gets_a_fixed_reply_without_a_search():
    state = make_state("hi", classified_intent="GENERAL_QUERY", classification_confidence=0.9)
    decision = run(SupervisorAgent, state, FakeBrain())["supervisor_decision"]
    assert decision["route"] == "response_generation" and decision["greeting"]
    update = run(ResponseGenerationAgent, {**state, "supervisor_decision": decision}, FakeBrain())
    assert update["generated_response"] == GREETING_MESSAGE


HISTORY = [
    {"role": "customer", "content": "Where is my order ord-2026-1004?"},
    {"role": "assistant", "content": "Order ORD-2026-1004 is processing."},
    {"role": "customer", "content": "And what about the payment for it?"},
]


def test_a_follow_up_resolves_the_order_from_the_conversation():
    assert rules.order_number_from_history(HISTORY, "And what about the payment for it?") == "ORD-2026-1004"


@pytest.mark.parametrize(
    ("history", "message"),
    [
        (HISTORY, "What about ORD-2026-1003?"),  # names its own order
        (HISTORY, "Show my support tickets"),  # no reference to an order
        ([{"role": "customer", "content": "Is it open?"}], "Is it open?"),  # nothing earlier
    ],
)
def test_no_order_is_assumed_without_a_reference(history, message):
    assert rules.order_number_from_history(history, message) is None


def test_classification_fills_the_order_for_a_follow_up():
    from app.agents.query_classification_agent import QueryClassificationAgent
    from tests.agents.test_agents import classification

    brain = FakeBrain(classification=classification("PAYMENT_ISSUE"))
    state = make_state("And what about the payment for it?", conversation_history=HISTORY)
    update = run(QueryClassificationAgent, state, brain)
    assert update["extracted_entities"]["order_number"] == "ORD-2026-1004"


@pytest.mark.parametrize(
    "message",
    [
        "Put me through to a supervisor",
        "get me a manager",
        "I want a supervisor",
        "I want to escalate this",
        "Please pass me to someone",
    ],
)
def test_wider_wording_asks_for_a_human(message):
    assert rules.HUMAN_REQUEST.search(message)


@pytest.mark.parametrize(
    "message",
    ["What is your escalation policy?", "Get me my invoice", "Where is my order?", "The manager said it ships Monday"],
)
def test_ordinary_messages_do_not_ask_for_a_human(message):
    assert not rules.HUMAN_REQUEST.search(message)
