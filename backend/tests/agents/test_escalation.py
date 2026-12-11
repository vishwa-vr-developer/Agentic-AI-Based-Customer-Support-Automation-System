"""Escalation must not depend on whether the knowledge base happens to have a passage."""

from __future__ import annotations

import pytest

from tests.evaluation import agent_eval


def _outcome(shop, intent: str, urgency: str) -> str:
    scenario = {
        "id": "case", "group": "core", "topic": "complaint",
        # Worded to match none of the keyword rules: only the model's labels carry the risk.
        "message": "The glass lid shattered and cut my hand.",
        "labels": {"intent": intent, "urgency": urgency, "sentiment": "NEGATIVE"},
        "agents": ["knowledge_base"], "outcome": "ESCALATED", "documents": True,
    }
    return agent_eval.run_scenario(shop, scenario, {}).actual_outcome


def test_a_help_article_does_not_resolve_an_urgent_product_complaint(shop) -> None:
    assert _outcome(shop, "PRODUCT_COMPLAINT", "HIGH") == "ESCALATED"


@pytest.mark.parametrize(("intent", "urgency"), [("PRODUCT_COMPLAINT", "MEDIUM"), ("GENERAL_QUERY", "HIGH")])
def test_other_questions_are_still_answered_from_the_documents(shop, intent, urgency) -> None:
    assert _outcome(shop, intent, urgency) == "ANSWERED"
