"""A scripted Gemini for workflow tests: real services, mocked network.

The answer depends on which structured schema the code asked for, so one fake serves
every agent in a graph run regardless of call order.
"""

from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import MagicMock

from app.agents.base import AgentDependencies
from app.models.enums import UserRole
from app.schemas.agents import HumanDecision
from app.services.gemini_service import GeminiService
from app.workflows.configuration import WorkflowSettings
from tests.fixtures import ai_fakes

CUSTOMER = uuid.UUID("11111111-1111-1111-1111-111111111111")
OTHER_CUSTOMER = uuid.UUID("22222222-2222-2222-2222-222222222222")


def classification(intent: str = "GENERAL_QUERY", confidence: float = 0.95, **entities: Any) -> dict[str, Any]:
    return {
        "intent": intent,
        "confidence": confidence,
        "explanation": "test",
        "entities": entities,
        "missing_information": [],
    }


def sentiment(
    value: str = "NEUTRAL", frustration: str = "LOW", urgency: str = "LOW", escalate: bool = False
) -> dict[str, Any]:
    return {
        "sentiment": value,
        "confidence": 0.9,
        "frustration_level": frustration,
        "anger_level": "NONE",
        "urgency": urgency,
        "dissatisfaction": value == "NEGATIVE",
        "escalation_recommended": escalate,
        "explanation": "test",
    }


def reply(text: str = "Here is what I can tell you.", sources: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"reply": text, "next_steps": [], "used_sources": list(sources), "information_missing": False}


class FakeBrain:
    """Set an attribute to a payload, or to an exception to make that call fail."""

    def __init__(self, **answers: Any) -> None:
        self.classification: Any = classification()
        self.sentiment: Any = sentiment()
        self.reply: Any = reply()
        self.summary: Any = "Issue: test case"
        self.rerank: Any = {"scores": []}
        for name, value in answers.items():
            setattr(self, name, value)
        self.calls: list[tuple[str, str]] = []

    def generate_content(self, *, model: str, contents: str, config: Any) -> Any:
        schema = config.response_json_schema
        kind = {
            None: "summary",
            "IntentClassification": "classification",
            "SentimentAnalysis": "sentiment",
            "CustomerReplyDraft": "reply",
            "RerankResult": "rerank",
        }[schema["title"] if schema else None]
        self.calls.append((kind, contents))
        answer = getattr(self, kind)
        if isinstance(answer, BaseException):
            raise answer
        return ai_fakes.response(answer)

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.calls]


def make_deps(brain: FakeBrain, retriever: Any = None, **workflow_settings: Any) -> AgentDependencies:
    client = MagicMock()
    client.models.generate_content.side_effect = brain.generate_content
    gemini = GeminiService(ai_fakes.settings(), client=client, sleep=lambda _: None)
    settings = WorkflowSettings(_env_file=None, **workflow_settings)
    return AgentDependencies.create(gemini=gemini, settings=settings, retriever=retriever)


def decision(approved: bool, role: UserRole = UserRole.SUPPORT_AGENT) -> HumanDecision:
    return HumanDecision(approved=approved, reviewer_id=uuid.uuid4(), reviewer_role=role, notes="checked")
