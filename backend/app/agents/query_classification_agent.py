"""Query Classification Agent: intent, entities and missing information (Phase 3 service)."""

from __future__ import annotations

from typing import Any

from app.agents import rules
from app.agents.base import AgentDependencies, error_entry, history_lines
from app.core.exceptions import ConfigurationError, GeminiError, is_provider_outage
from app.schemas.agents import AgentName
from app.workflows.state import SupportState


class QueryClassificationAgent:
    name = AgentName.CLASSIFICATION

    def __init__(self, deps: AgentDependencies) -> None:
        self.deps = deps

    def __call__(self, state: SupportState) -> dict[str, Any]:
        try:
            result = self.deps.classification.classify(
                state["user_message"],
                history=history_lines(state, limit=self.deps.settings.agent_history_limit),
            )
        except (GeminiError, ConfigurationError) as exc:
            # No guessing: the Supervisor sends unclassified cases to a human.
            return {
                "classified_intent": None,
                "classification_confidence": 0.0,
                "model_unavailable": is_provider_outage(exc),
                "error_messages": [error_entry(self.name, exc)],
            }
        entities = result.entities.model_dump(mode="json", exclude_none=True)
        missing = result.missing_information
        if not entities.get("order_number"):
            earlier = rules.order_number_from_history(state.get("conversation_history", []), state["user_message"])
            if earlier:
                entities["order_number"] = earlier
                missing = [m for m in missing if "order number" not in m.lower()]
        return {
            "classified_intent": result.intent.value,
            "classification_confidence": result.confidence,
            "extracted_entities": entities,
            "missing_information": missing,
        }
