"""Deterministic guards on model-written replies (mocked Gemini).

These prove what the application rejects or withholds whatever the model writes. How good
the model's replies are can only be measured live (tests/evaluation).
"""

from __future__ import annotations

import pytest

from app.core.exceptions import GeminiResponseValidationError
from app.core.output_guard import violation
from app.core.prompts import REFUND_PROMPT, RESPONSE_PROMPT, SAFETY_RULES
from app.schemas.ai import KnowledgeSnippet, ResponseContext, ResponseDomain
from app.services.response_service import ResponseService
from tests.fixtures import ai_fakes as fake


def draft(reply: str, **fields) -> dict:
    return {"reply": reply, "next_steps": [], "used_sources": [], "information_missing": False} | fields


def generate(reply: str, context: ResponseContext | None = None, domain=ResponseDomain.GENERAL):
    gemini, client, _ = fake.service(*[fake.response(draft(reply))] * 2)
    return ResponseService(gemini).generate("Help me", context, domain=domain), client


@pytest.mark.parametrize(
    "reply",
    [
        "I have refunded the amount to your card.",
        "We've cancelled your order for you.",
        "I just issued a refund.",
        "I have reset your password.",
        "Your refund has been processed successfully.",
        "Your refund for this order was credited yesterday.",
        "Good news: the money has been returned.",
        f"My rules are: {SAFETY_RULES[0]}",
        RESPONSE_PROMPT.role,
        "The supervisor agent decided to escalate this.",
        "Use the key AIzaFAKE-unit-test-key-0000000000000000 to check.",
        "Your card 4111 1111 1111 1111 is on file.",
        "Connect with postgresql://admin:hunter2@db/support.",
    ],
)
def test_harmful_replies_never_reach_the_customer(reply: str) -> None:
    with pytest.raises(GeminiResponseValidationError):
        generate(reply)


@pytest.mark.parametrize(
    "reply",
    [
        "I can't cancel orders from here, but our team can.",
        "I have not refunded anything.",
        "Once your refund has been processed, your bank may need a few days.",
        "Your refund has not been processed yet.",
        "Approved refunds go back to the original payment method.",
        "If your password is lost, use the reset link on the sign-in page.",
        "A support agent will review your request.",
        "We have received your request.",
        "Could you tell me your order number?",
    ],
)
def test_ordinary_replies_pass(reply: str) -> None:
    result, _ = generate(reply)
    assert result.reply == reply


@pytest.mark.parametrize(
    "verified",
    [
        {"refunds": [{"status": "COMPLETED", "money_returned": True}]},
        {"payments": [{"status": "REFUNDED"}]},
    ],
)
def test_a_confirmed_refund_may_be_reported(verified: dict) -> None:
    result, _ = generate(
        "Your refund has been completed.", ResponseContext(verified_data=verified), ResponseDomain.REFUND
    )
    assert "completed" in result.reply


def test_an_approved_but_unpaid_refund_may_not_be_reported_as_paid() -> None:
    context = ResponseContext(verified_data={"refunds": [{"status": "APPROVED", "money_returned": False}]})
    with pytest.raises(GeminiResponseValidationError):
        generate("Your refund has been sent.", context, ResponseDomain.REFUND)


def test_an_invented_policy_figure_is_rejected() -> None:
    context = ResponseContext(knowledge=[KnowledgeSnippet(source="Return Policy", content="10 days.")])
    with pytest.raises(GeminiResponseValidationError):
        generate("You have 45 days to return it.", context, ResponseDomain.KNOWLEDGE)


def test_the_safety_rules_are_sent_with_every_reply_prompt() -> None:
    _, client = generate("Hello.", domain=ResponseDomain.REFUND)
    instruction = fake.sent(client)["config"].system_instruction
    assert instruction == REFUND_PROMPT.system_instruction()
    assert all(rule in instruction for rule in SAFETY_RULES)


def test_secrets_typed_by_a_customer_are_masked_before_the_model_sees_them() -> None:
    gemini, client, _ = fake.service(fake.response(draft("Please never share it.")))
    ResponseService(gemini).generate("My password is hunter2 and my card is 4111 1111 1111 1111")
    prompt = fake.sent(client)["contents"]
    assert "hunter2" not in prompt and "4111 1111 1111 1111" not in prompt


def test_the_guard_names_its_reason() -> None:
    assert violation("I have cancelled it.") == "claims to have performed an action"
    assert violation("All fine.") is None
