"""Sentiment Analysis Agent. Its output is an estimate that informs routing and tone."""

from __future__ import annotations

from typing import Any

from app.agents.base import AgentDependencies, error_entry, history_lines
from app.core.exceptions import ConfigurationError, GeminiError
from app.schemas.agents import AgentName, FrustrationLevel
from app.schemas.ai import Level
from app.workflows.state import SupportState

_FRUSTRATION = {
    Level.NONE: FrustrationLevel.LOW,
    Level.LOW: FrustrationLevel.LOW,
    Level.MEDIUM: FrustrationLevel.MEDIUM,
    Level.HIGH: FrustrationLevel.HIGH,
}


class SentimentAgent:
    name = AgentName.SENTIMENT

    def __init__(self, deps: AgentDependencies) -> None:
        self.deps = deps

    def __call__(self, state: SupportState) -> dict[str, Any]:
        if state.get("model_unavailable"):
            return {}  # retrying with backoff again would only delay the hand-over to a person
        try:
            result = self.deps.sentiment.analyze(
                state["user_message"],
                history=history_lines(state, limit=self.deps.settings.agent_history_limit),
            )
        except (GeminiError, ConfigurationError) as exc:
            # Non-fatal: continue without a tone signal.
            return {"error_messages": [error_entry(self.name, exc)]}
        return {
            "customer_sentiment": result.sentiment.value,
            "frustration_level": _FRUSTRATION[result.frustration_level].value,
            "anger_level": result.anger_level.value,
            "urgency_level": result.urgency.value,
            "sentiment_recommends_escalation": result.escalation_recommended,
        }
