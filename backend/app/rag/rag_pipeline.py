"""The complete RAG pipeline as one call: ``answer_with_rag``.

Inside the multi-agent graph the same two halves are used separately (Knowledge Base
Agent retrieves, Response Generation Agent writes), so each turn makes one generation
call. This class serves direct callers such as evaluation and future admin tools.
"""

from __future__ import annotations

import logging

from app.core.exceptions import AppError, ConfigurationError, GeminiError
from app.rag.retrieval_service import RetrievalService
from app.rag.retriever import preprocess_query
from app.rag.schemas import (
    NOT_FOUND_MESSAGE,
    UNAVAILABLE_ANSWER,
    EvidenceLevel,
    RagAnswer,
    RetrievalFilters,
    RetrievalStatus,
    RetrievedChunk,
)
from app.schemas.ai import ResponseContext, ResponseDomain
from app.services.response_service import ResponseService

logger = logging.getLogger(__name__)

STRONG_MARGIN = 0.10  # how far above the threshold the best passage is for HIGH evidence


class RagPipeline:
    def __init__(self, retrieval: RetrievalService | None, responses: ResponseService | None = None) -> None:
        self.retrieval = retrieval
        self.responses = responses or ResponseService()

    def answer_with_rag(self, query: str, filters: RetrievalFilters | None = None) -> RagAnswer:
        """Answer from PUBLIC knowledge documents (unless ``filters`` says otherwise).

        Failures are reported in the result, never raised, except for an empty query.
        """
        query = preprocess_query(query)
        if self.retrieval is None:
            return self._no_answer(UNAVAILABLE_ANSWER, RetrievalStatus.DISABLED)
        try:
            context = self.retrieval.search(query, filters)
        except AppError as exc:  # embedding, configuration or database failure
            logger.error("RAG retrieval failed: %s", type(exc).__name__)
            return self._no_answer(UNAVAILABLE_ANSWER, RetrievalStatus.FAILED)
        if not context.chunks:
            return self._no_answer(NOT_FOUND_MESSAGE, RetrievalStatus.NO_RELEVANT_DOCUMENTS)

        try:
            reply = self.responses.generate(
                query, ResponseContext(knowledge=context.snippets()), domain=ResponseDomain.KNOWLEDGE
            )
        except (GeminiError, ConfigurationError) as exc:
            logger.error("RAG generation failed: %s", type(exc).__name__)
            return self._no_answer(UNAVAILABLE_ANSWER, RetrievalStatus.SUCCESS, context.chunks)

        evidence = self._assess(context.chunks, reply.used_sources, reply.information_missing)
        return RagAnswer(
            answer=reply.reply,
            retrieved_sources=context.chunks,
            cited_sources=reply.used_sources,
            next_steps=reply.next_steps,
            evidence=evidence,
            retrieval_status=RetrievalStatus.SUCCESS,
            requires_human_review=evidence in (EvidenceLevel.NONE, EvidenceLevel.LOW),
        )

    def _assess(self, chunks: list[RetrievedChunk], cited: list[str], missing: bool) -> EvidenceLevel:
        if missing:
            return EvidenceLevel.NONE
        if not cited:
            return EvidenceLevel.LOW
        threshold = self.retrieval.settings.similarity_threshold  # type: ignore[union-attr]
        best = max(c.similarity_score for c in chunks if c.label in cited)
        return EvidenceLevel.HIGH if best >= threshold + STRONG_MARGIN else EvidenceLevel.MODERATE

    @staticmethod
    def _no_answer(
        message: str, status: RetrievalStatus, chunks: list[RetrievedChunk] | None = None
    ) -> RagAnswer:
        return RagAnswer(
            answer=message,
            retrieved_sources=chunks or [],
            evidence=EvidenceLevel.NONE,
            retrieval_status=status,
            requires_human_review=True,
        )
