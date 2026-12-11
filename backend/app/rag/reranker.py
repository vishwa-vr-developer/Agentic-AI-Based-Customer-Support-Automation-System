"""Optional Gemini reranking (``RAG_RERANKING_ENABLED``; one extra model call per query).

If the call fails the vector-similarity order is kept: reranking never breaks retrieval.
"""

from __future__ import annotations

import logging

from pydantic import BaseModel, Field

from app.core.exceptions import ConfigurationError, GeminiError
from app.core.prompts import render_blocks
from app.core.prompts.rerank import RERANK_PROMPT
from app.rag.schemas import RetrievedChunk
from app.services.gemini_service import GeminiService

logger = logging.getLogger(__name__)

MAX_PASSAGE_CHARS = 1500


class PassageScore(BaseModel):
    index: int
    relevance: int = Field(ge=0, le=3)


class RerankResult(BaseModel):
    scores: list[PassageScore]


class GeminiReranker:
    def __init__(self, gemini: GeminiService | None = None) -> None:
        self.gemini = gemini or GeminiService()

    def rerank(self, query: str, chunks: list[RetrievedChunk], *, limit: int) -> list[RetrievedChunk]:
        """Order by model relevance (similarity breaks ties) and drop unrelated passages."""
        if len(chunks) < 2:
            return chunks[:limit]
        passages = [
            {"index": i, "text": c.chunk_content[:MAX_PASSAGE_CHARS]} for i, c in enumerate(chunks)
        ]
        try:
            result = self.gemini.generate_structured_response(
                render_blocks({"passages": passages, "customer_message": query}),
                RerankResult,
                system_instruction=RERANK_PROMPT.system_instruction(),
            ).data
        except (GeminiError, ConfigurationError) as exc:
            logger.warning("Reranking failed (%s); keeping similarity order", type(exc).__name__)
            return chunks[:limit]
        scores = {s.index: s.relevance for s in result.scores}
        ranked = sorted(
            (i for i in range(len(chunks)) if scores.get(i, 1) > 0),  # unscored passages are kept
            key=lambda i: (-scores.get(i, 1), -chunks[i].similarity_score),
        )
        return [chunks[i] for i in ranked[:limit]]
