"""Query preprocessing, query embedding and similarity search with a relevance threshold."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import InvalidInputError, RetrievalError
from app.core.redaction import redact
from app.database.connection import safe_error
from app.database.session import get_session_factory
from app.rag.config import RagSettings, get_rag_settings
from app.rag.embedding_manager import EmbeddingManager
from app.rag.schemas import RetrievalFilters, RetrievedChunk
from app.rag.vector_store import VectorStore

logger = logging.getLogger(__name__)

MAX_QUERY_CHARS = 2000


def preprocess_query(query: str) -> str:
    """Collapse whitespace, mask secrets and cap the length."""
    cleaned = redact(" ".join((query or "").split()))[:MAX_QUERY_CHARS]
    if not cleaned:
        raise InvalidInputError("The query must not be empty")
    return cleaned


class Retriever:
    def __init__(
        self,
        embeddings: EmbeddingManager | None = None,
        session_factory: Callable[[], Session] | None = None,
        settings: RagSettings | None = None,
        store: VectorStore | None = None,
    ) -> None:
        self.embeddings = embeddings or EmbeddingManager()
        self._session_factory = session_factory
        self.settings = settings or get_rag_settings()
        self.store = store or VectorStore()

    def retrieve(
        self,
        query: str,
        *,
        filters: RetrievalFilters | None = None,
        top_k: int | None = None,
        similarity_threshold: float | None = None,
    ) -> list[RetrievedChunk]:
        """Most similar chunks at or above the threshold, best first.

        Raises:
            InvalidInputError: empty query.
            GeminiError / ConfigurationError: the query could not be embedded.
            RetrievalError: the database search failed.
        """
        started = time.perf_counter()
        vector = self.embeddings.embed_query(preprocess_query(query))
        embedded = time.perf_counter()
        factory = self._session_factory or get_session_factory()
        try:
            with factory() as session, session.begin():
                hits = self.store.search(
                    session,
                    vector,
                    top_k=top_k or self.settings.top_k,
                    similarity_threshold=(
                        self.settings.similarity_threshold
                        if similarity_threshold is None
                        else similarity_threshold
                    ),
                    filters=filters or RetrievalFilters(),
                    embedding_model=self.embeddings.model,
                )
        except SQLAlchemyError as exc:
            logger.error("Vector search failed: %s", safe_error(exc))
            raise RetrievalError("The knowledge base could not be searched") from exc
        logger.info(
            "retrieval: %d chunk(s) above threshold, best=%s, embedding=%.0fms, search=%.0fms",
            len(hits), f"{hits[0].similarity_score:.3f}" if hits else "none",
            (embedded - started) * 1000, (time.perf_counter() - embedded) * 1000,
        )
        return hits
