"""Classification, sentiment, response generation, prompts and redaction (mocked model)."""

from __future__ import annotations

import logging

import pytest
from pydantic import ValidationError

from app.core.exceptions import GeminiResponseValidationError, InvalidInputError
from app.core.logging import RedactingFilter
from app.core.prompts import ALL_PROMPTS, SAFETY_RULES
from app.core.redaction import redact
from app.schemas.ai import (
    IntentCategory,
    IntentClassification,
    KnowledgeSnippet,
    Level,
    ResponseContext,
    ResponseDomain,
    Sentiment,
)
from app.services.classification_service import ClassificationService
from app.services.response_service import ResponseService, strip_sensitive
from app.services.sentiment_service import SentimentService
from tests.fixtures import ai_fakes as fake


def classification(**overrides):
    payload = {
        "intent": "ORDER_TRACKING",
        "confidence": 0.93,
        "explanation": "Asks where an order is.",
        "entities": {"order_number": "ORD-2026-1002"},
        "missing_information": [],
    }
    payload.update(overrides)
    return payload


def sentiment(**overrides):
    payload = {
        "sentiment": "NEGATIVE", "confidence": 0.8, "frustration_level": "HIGH", "anger_level": "MEDIUM",
        "urgency": "HIGH", "dissatisfaction": True, "escalation_recommended": True,
        "explanation": "Strong complaint wording.",
    }
    payload.update(overrides)
    return payload


def draft(reply="Your order is on its way.", **overrides):
    payload = {"reply": reply, "next_steps": [], "used_sources": [], "information_missing": False}
    payload.update(overrides)
    return payload


# -------------------------------------------------------------------- prompts
def test_eight_prompts_have_every_required_section() -> None:
    assert len(ALL_PROMPTS) == 8 and len({p.name for p in ALL_PROMPTS}) == 8
    for prompt in ALL_PROMPTS:
        text = prompt.system_instruction()
        for heading in ("# Role", "# Task", "# Input", "# Output", "# Context handling", "# Safety"):
            assert heading in text, f"{prompt.name} lacks {heading}"
        assert all(rule in text for rule in SAFETY_RULES)


# ------------------------------------------------------------- classification
@pytest.mark.parametrize("intent", [c.value for c in IntentCategory])
def test_every_intent_category_is_accepted(intent: str) -> None:
    gemini, _, _ = fake.service(fake.response(classification(intent=intent)))
    assert ClassificationService(gemini).classify("Where is ORD-2026-1002?").intent == intent


def test_classification_returns_structured_output_with_system_prompt() -> None:
    gemini, client, _ = fake.service(fake.response(classification()))
    result = ClassificationService(gemini).classify("Where is ord-2026-1002?", history=["Hi"])
    assert isinstance(result, IntentClassification)
    assert result.entities.order_number == "ORD-2026-1002"
    assert not ClassificationService.is_ambiguous(result)
    call = fake.sent(client)
    assert "intent classifier" in call["config"].system_instruction
    assert "Where is ord-2026-1002?" in call["contents"] and "conversation_history" in call["contents"]
    assert call["config"].tools is None  # the classifier cannot act on anything


def test_invented_identifiers_are_removed() -> None:
    gemini, _, _ = fake.service(fake.response(classification(entities={"order_number": "ORD-9999"})))
    assert ClassificationService(gemini).classify("Where is my order?").entities.order_number is None


def test_ambiguous_query_is_flagged() -> None:
    gemini, _, _ = fake.service(
        fake.response(classification(intent="GENERAL_QUERY", confidence=0.3, entities={},
                                     missing_information=["what the problem is"]))
    )
    result = ClassificationService(gemini).classify("it does not work")
    assert ClassificationService.is_ambiguous(result) and result.missing_information


@pytest.mark.parametrize("bad", [{"confidence": 1.4}, {"confidence": -0.1}, {"intent": "SOMETHING_ELSE"}])
def test_invalid_model_output_raises(bad) -> None:
    gemini, _, _ = fake.service(*[fake.response(classification(**bad))] * 2)
    with pytest.raises(GeminiResponseValidationError):
        ClassificationService(gemini).classify("hello")


def test_confidence_range_is_enforced_by_schema() -> None:
    with pytest.raises(ValidationError):
        IntentClassification(intent="GENERAL_QUERY", confidence=2, explanation="x")


def test_empty_message_is_rejected() -> None:
    gemini, client, _ = fake.service()
    for service in (ClassificationService(gemini).classify, SentimentService(gemini).analyze):
        with pytest.raises(InvalidInputError):
            service("  ")
    client.models.generate_content.assert_not_called()


def test_card_numbers_are_redacted_before_reaching_the_model() -> None:
    gemini, client, _ = fake.service(fake.response(classification(entities={})))
    ClassificationService(gemini).classify("My card 4111 1111 1111 1111 cvv: 123 was charged twice")
    prompt = fake.sent(client)["contents"]
    assert "4111" not in prompt and "123" not in prompt and "[REDACTED_CARD]" in prompt


# ------------------------------------------------------------------ sentiment
def test_sentiment_returns_validated_enums() -> None:
    gemini, _, _ = fake.service(fake.response(sentiment()))
    result = SentimentService(gemini).analyze("This is the third time! Fix it now!")
    assert result.sentiment is Sentiment.NEGATIVE and result.frustration_level is Level.HIGH
    assert result.escalation_recommended is True  # a recommendation only


def test_sentiment_rejects_unknown_values() -> None:
    gemini, _, _ = fake.service(*[fake.response(sentiment(sentiment="FURIOUS"))] * 2)
    with pytest.raises(GeminiResponseValidationError):
        SentimentService(gemini).analyze("grr")


# ------------------------------------------------------------------- response
def test_response_separates_trust_levels_and_strips_sensitive_fields() -> None:
    gemini, client, _ = fake.service(fake.response(draft(used_sources=["Return Policy", "Made Up"])))
    context = ResponseContext(
        verified_data={"order": {"order_number": "ORD-2026-1002", "status": "SHIPPED"},
                       "user": {"hashed_password": "HASHVALUE", "execution_logs": ["LOGVALUE"]}},
        knowledge=[KnowledgeSnippet(source="Return Policy", content="15 days.")],
        unverified_information=["Customer says it is damaged"],
        missing_information=["delivery date"],
    )
    result = ResponseService(gemini).generate("Where is it?", context, domain=ResponseDomain.ORDER)
    prompt = fake.sent(client)["contents"]
    for block in ("verified_data", "knowledge_base", "unverified_information", "missing_information"):
        assert f'<data name="{block}">' in prompt
    assert "HASHVALUE" not in prompt and "LOGVALUE" not in prompt
    assert result.used_sources == ["Return Policy"]  # unknown citation removed
    assert "orders and delivery" in fake.sent(client)["config"].system_instruction


def test_missing_context_is_declared_to_the_model() -> None:
    gemini, client, _ = fake.service(fake.response(draft(information_missing=True)))
    result = ResponseService(gemini).generate("Where is my parcel?")
    assert "No account data or policy information" in fake.sent(client)["contents"]
    assert result.information_missing


def test_fabricated_tracking_number_is_rejected() -> None:
    gemini, client, _ = fake.service(*[fake.response(draft("Tracking number is TRK-555555."))] * 2)
    with pytest.raises(GeminiResponseValidationError):
        ResponseService(gemini).generate("Where is my order?")
    assert client.models.generate_content.call_count == 2


def test_supplied_identifiers_are_allowed() -> None:
    gemini, _, _ = fake.service(fake.response(draft("ORD-2026-1002 ships as TRK-100002.")))
    context = ResponseContext(verified_data={"order": "ORD-2026-1002", "tracking": "TRK-100002"})
    assert "TRK-100002" in ResponseService(gemini).generate("Where?", context).reply


def test_strip_sensitive_is_recursive() -> None:
    assert strip_sensitive({"a": [{"card_number": "1", "ok": 2}], "api_key": "x"}) == {"a": [{"ok": 2}]}


# ------------------------------------------------------------------ redaction
def test_redaction_masks_secrets_but_keeps_ordinary_numbers() -> None:
    text = redact(f"key {fake.FAKE_KEY} password=hunter2 postgresql://u:pw@h/db order 1234567890123")
    assert fake.FAKE_KEY not in text and "hunter2" not in text and ":pw@" not in text
    assert "1234567890123" in text  # fails the card checksum, so it is left alone


def test_logging_filter_redacts_records() -> None:
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "key=%s", (fake.FAKE_KEY,), None)
    assert RedactingFilter().filter(record)
    assert fake.FAKE_KEY not in record.getMessage()
