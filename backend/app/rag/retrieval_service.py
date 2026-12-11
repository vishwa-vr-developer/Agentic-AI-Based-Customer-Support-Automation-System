"""Retrieval as used by the application: search, optional rerank, context building.

Implements the ``KnowledgeRetriever`` interface of the Phase 4 Knowledge Base Agent.
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.orm import Session

from app.rag.config import RagSettings, get_rag_settings
from app.rag.context_builder import BuiltContext, build_context
from app.rag.embedding_manager import EmbeddingManager
from app.rag.reranker import GeminiReranker
from app.rag.retriever import Retriever, preprocess_query
from app.rag.schemas import RetrievalFilters
from app.schemas.agents import RetrievalRequest, RetrievedDocument
from app.services.gemini_service import GeminiService

RERANK_CANDIDATE_FACTOR = 3
MAX_CANDIDATES = 20


class RetrievalService:
    def __init__(self, retriever: Retriever, reranker: GeminiReranker | None = None) -> None:
        self.retriever = retriever
        self.reranker = reranker
        self.settings = retriever.settings

    def search(
        self,
        query: str,
        filters: RetrievalFilters | None = None,
        *,
        top_k: int | None = None,
        similarity_threshold: float | None = None,
    ) -> BuiltContext:
        top_k = top_k or self.settings.top_k
        candidates = (
            min(top_k * RERANK_CANDIDATE_FACTOR, MAX_CANDIDATES) if self.reranker else top_k
        )
        chunks = self.retriever.retrieve(
            query, filters=filters, top_k=candidates, similarity_threshold=similarity_threshold
        )
        if self.reranker and chunks:
            chunks = self.reranker.rerank(preprocess_query(query), chunks, limit=top_k)
        return build_context(
            chunks,
            max_chunks=self.settings.max_context_chunks,
            max_chars=self.settings.max_context_chars,
        )

    def retrieve(self, request: RetrievalRequest) -> list[RetrievedDocument]:
        """Agent-facing form. Searches PUBLIC documents only."""
        context = self.search(
            request.query,
            RetrievalFilters(category=request.category, document_ids=request.document_ids),
            top_k=request.top_k,
            similarity_threshold=request.similarity_threshold,
        )
        return [
            RetrievedDocument(
                source=c.label,
                content=c.chunk_content,
                similarity=round(c.similarity_score, 4),
                chunk_id=str(c.chunk_id),
                document_id=str(c.document_id),
                document_name=c.document_name,
                page_number=c.page_number,
                section_title=c.section_title,
            )
            for c in context.chunks
        ]


def create_retrieval_service(
    gemini: GeminiService | None = None,
    settings: RagSettings | None = None,
    embeddings: EmbeddingManager | None = None,
    session_factory: Callable[[], Session] | None = None,
) -> RetrievalService | None:
    """Application wiring. Returns None when ``RAG_ENABLED`` is false."""
    settings = settings or get_rag_settings()
    if not settings.enabled:
        return None
    retriever = Retriever(embeddings, session_factory, settings)
    reranker = GeminiReranker(gemini) if settings.reranking_enabled else None
    return RetrievalService(retriever, reranker)
