"""Dependencies and helpers shared by the agents.

Each agent is a callable ``(state) -> partial state update``. Agents never call each
other; they communicate only through the shared state.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from app.core.authorization import Actor
from app.core.exceptions import AppError
from app.schemas.agents import AgentName, AgentResult, ResultStatus, RetrievalRequest, RetrievedDocument
from app.services.classification_service import ClassificationService
from app.services.gemini_service import GeminiService
from app.services.response_service import ResponseService, strip_sensitive
from app.services.sentiment_service import SentimentService
from app.tools.base import ToolResult, ToolStatus
from app.tools.toolkit import SupportTools
from app.workflows.configuration import WorkflowSettings, get_workflow_settings
from app.workflows.state import SupportState


class KnowledgeRetriever(Protocol):
    """Implemented by ``app.rag.retrieval_service.RetrievalService``."""

    def retrieve(self, request: RetrievalRequest) -> list[RetrievedDocument]: ...


@dataclass
class AgentDependencies:
    classification: ClassificationService
    sentiment: SentimentService
    responses: ResponseService
    gemini: GeminiService
    settings: WorkflowSettings
    retriever: KnowledgeRetriever | None = None
    tools: SupportTools | None = None  # database operations; None = nothing is looked up

    @classmethod
    def create(
        cls,
        gemini: GeminiService | None = None,
        settings: WorkflowSettings | None = None,
        retriever: KnowledgeRetriever | None = None,
        tools: SupportTools | None = None,
    ) -> AgentDependencies:
        """Wire every agent to one shared Phase 3 Gemini service."""
        gemini = gemini or GeminiService()
        return cls(
            classification=ClassificationService(gemini),
            sentiment=SentimentService(gemini),
            responses=ResponseService(gemini),
            gemini=gemini,
            settings=settings or get_workflow_settings(),
            retriever=retriever,
            tools=tools,
        )


def history_lines(state: SupportState, *, limit: int, include_current: bool = False) -> list[str]:
    history = state.get("conversation_history", [])
    if not include_current and history and history[-1].get("content") == state.get("user_message"):
        history = history[:-1]
    labels = {"customer": "Customer", "assistant": "Assistant"}
    return [f"{labels.get(m['role'], m['role'])}: {m['content']}" for m in history[-limit:]]


def error_entry(agent: AgentName, exc: BaseException) -> dict[str, str]:
    """Safe error record: only ``AppError`` messages are guaranteed free of sensitive data."""
    message = str(exc) if isinstance(exc, AppError) else "unexpected error"
    return {"agent": agent.value, "type": type(exc).__name__, "message": message}


def result_update(result: AgentResult) -> dict[str, Any]:
    return {"agent_results": [result.model_dump(mode="json")]}


def entity(state: SupportState, name: str) -> str | None:
    return (state.get("extracted_entities") or {}).get(name) or None


def verified_context(
    state: SupportState, key: str, agent: AgentName
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """Backend-supplied data, accepted only if it belongs to this customer and this order."""
    context = state.get(key)  # type: ignore[literal-required]
    if not context:
        return None, []
    owner = context.get("customer_id")
    if owner is not None and str(owner) != state.get("customer_id"):
        return None, [{"agent": agent.value, "type": "OwnershipMismatch",
                       "message": f"{key} belongs to another customer and was discarded"}]
    mentioned, supplied = entity(state, "order_number"), context.get("order_number")
    if mentioned and supplied and str(supplied).lower() != mentioned.lower():
        return None, []  # data for a different order than the one being asked about
    cleaned = strip_sensitive({k: v for k, v in context.items() if k != "customer_id"})
    return cleaned, []


def customer_actor(state: SupportState) -> Actor:
    """Agents act with exactly the rights of the customer in the conversation."""
    return Actor.customer(uuid.UUID(state["customer_id"]))


class ToolCalls:
    """Collects what one agent step did with the tools, for the trace and error list."""

    def __init__(self, agent: AgentName) -> None:
        self.agent = agent
        self.log: list[dict[str, Any]] = []
        self.errors: list[dict[str, str]] = []

    def add(self, result: ToolResult) -> ToolResult:
        self.log.append(result.log_entry())
        if result.status not in (ToolStatus.OK, ToolStatus.NOT_FOUND):
            self.errors.append(
                {"agent": self.agent.value, "type": f"Tool{result.status.value}", "message": result.message}
            )
        return result


def lookup_status(result: ToolResult) -> ResultStatus:
    """A record that is missing and one that belongs to someone else look the same."""
    if result.ok:
        return ResultStatus.DATA_AVAILABLE
    if result.status in (ToolStatus.NOT_FOUND, ToolStatus.DENIED, ToolStatus.INVALID_INPUT):
        return ResultStatus.NOT_FOUND
    return ResultStatus.FAILED


LOOKUP_SUMMARIES = {
    ResultStatus.NOT_FOUND: "No matching record was found for this customer.",
    ResultStatus.FAILED: "The records could not be read.",
}
