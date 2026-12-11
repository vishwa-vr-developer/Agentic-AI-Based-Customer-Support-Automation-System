"""Knowledge Base Agent.

Prepares the retrieval request, runs RAG retrieval (``app.rag.RetrievalService``) and
collects passages with their sources. The grounded answer itself is written once, by the
Response Generation Agent, with the knowledge-base prompt. Without a retriever
(``RAG_ENABLED=false``) and without supplied documents, nothing is retrieved.
"""

from __future__ import annotations

from typing import Any

from app.agents.base import AgentDependencies, error_entry, result_update
from app.schemas.agents import (
    AgentName,
    AgentResult,
    ResultStatus,
    RetrievalRequest,
    RetrievedDocument,
)
from app.workflows.state import SupportState


class KnowledgeBaseAgent:
    name = AgentName.KNOWLEDGE

    def __init__(self, deps: AgentDependencies) -> None:
        self.deps = deps

    def __call__(self, state: SupportState) -> dict[str, Any]:
        request = RetrievalRequest(query=state["user_message"])
        errors: list[dict[str, str]] = []
        documents = [RetrievedDocument.model_validate(d) for d in state.get("retrieved_documents", [])]
        status = ResultStatus.DATA_AVAILABLE

        if not documents:
            if self.deps.retriever is None:
                status = ResultStatus.RETRIEVAL_UNAVAILABLE
            else:
                try:
                    documents = self.deps.retriever.retrieve(request)
                    status = (
                        ResultStatus.DATA_AVAILABLE if documents else ResultStatus.NO_RELEVANT_DOCUMENTS
                    )
                except Exception as exc:  # a retriever outage must not crash the workflow
                    status = ResultStatus.FAILED
                    errors.append(error_entry(self.name, exc))

        sources = list(dict.fromkeys(d.source for d in documents))
        summaries = {
            ResultStatus.DATA_AVAILABLE: "Reference passages are available.",
            ResultStatus.RETRIEVAL_UNAVAILABLE: "Knowledge retrieval is not available.",
            ResultStatus.NO_RELEVANT_DOCUMENTS: "No relevant company document was found.",
            ResultStatus.FAILED: "Knowledge retrieval failed.",
        }
        result = AgentResult(
            agent=self.name, status=status, summary=summaries[status], details={"sources": sources}
        )
        return {
            **result_update(result),
            "retrieved_documents": [d.model_dump(mode="json") for d in documents],
            "knowledge_context": {
                "request": request.model_dump(mode="json"),
                "status": status.value,
                "sources": sources,
            },
            "error_messages": errors,
        }
