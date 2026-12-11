"""Similarity search over ``document_chunks`` using pgvector (0.8 or newer).

This module only needs a query embedding (``Sequence[float]``) and works with any
vectors of the configured dimension, including the synthetic vectors used by tests.
Query embeddings are produced by ``app.rag.retriever``.
"""

from __future__ import annotations

import logging
import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.exceptions import EmbeddingDimensionError, InvalidSearchParameterError
from app.database.config import get_database_settings
from app.database.session import session_scope
from app.models import DocumentChunk, DocumentVisibility, IngestionStatus, KnowledgeDocument

logger = logging.getLogger(__name__)

MAX_TOP_K = 100
EF_SEARCH = 100  # HNSW candidate list (default 40): more recall for a few ms


class DistanceMetric(StrEnum):
    """Supported pgvector distance functions.

    * COSINE - ``<=>``; similarity = 1 - distance, in [-1, 1]. Backed by the HNSW index.
    * L2 - ``<->``; similarity = 1 / (1 + distance), in (0, 1].
    * INNER_PRODUCT - ``<#>`` (negated inner product); similarity = the inner product.
      For unit-length vectors this ranks identically to cosine.

    Only the cosine metric has a dedicated index; L2 and inner product use an exact
    scan, which is fine for the expected data volume (thousands of chunks).
    """

    COSINE = "cosine"
    L2 = "l2"
    INNER_PRODUCT = "inner_product"


@dataclass(frozen=True)
class SimilarChunk:
    """One search hit with document metadata and similarity information."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_name: str
    original_filename: str
    chunk_index: int
    chunk_content: str
    metadata: dict[str, Any] = field(default_factory=dict)
    source: str | None = None
    distance: float = 0.0
    similarity: float = 0.0


def validate_embedding(embedding: Sequence[float], dimension: int | None = None) -> list[float]:
    """Return ``embedding`` as a list of floats after validating size and values."""
    expected = dimension or get_database_settings().embedding_dimension
    values = [float(x) for x in embedding]  # raises TypeError/ValueError for non-numeric input
    if len(values) != expected:
        raise EmbeddingDimensionError(
            f"Embedding has {len(values)} dimensions but the database column uses {expected}"
        )
    if not all(math.isfinite(x) for x in values):
        raise InvalidSearchParameterError("Embedding contains NaN or infinite values")
    return values


def _similarity(metric: DistanceMetric, distance: float) -> float:
    if metric is DistanceMetric.COSINE:
        return 1.0 - distance
    if metric is DistanceMetric.L2:
        return 1.0 / (1.0 + distance)
    return -distance  # pgvector's <#> returns the negative inner product


def search_similar_documents(
    query_embedding: Sequence[float],
    top_k: int = 5,
    similarity_threshold: float = 0.0,
    *,
    metric: DistanceMetric = DistanceMetric.COSINE,
    only_completed_documents: bool = True,
    document_ids: Sequence[uuid.UUID] | None = None,
    category: str | None = None,
    visibilities: Sequence[DocumentVisibility] | None = None,
    embedding_model: str | None = None,
    session: Session | None = None,
) -> list[SimilarChunk]:
    """Return the ``top_k`` chunks most similar to ``query_embedding``.

    Args:
        query_embedding: Vector with exactly ``EMBEDDING_DIMENSION`` components.
        top_k: Maximum number of chunks to return (1..100).
        similarity_threshold: Chunks whose similarity is below this value are dropped.
            For cosine it is typically within [0, 1].
        metric: Distance function; cosine by default.
        only_completed_documents: Restrict to current documents whose ingestion finished.
        document_ids / category / visibilities: Optional document restrictions. This is a
            low-level function: callers serving customers must pass ``visibilities``.
        embedding_model: Only compare against chunks embedded by this model.
        session: Existing session to use; a short-lived one is created if omitted.

    Results are ordered most-similar first. All values are bound as query parameters.

    Raises:
        EmbeddingDimensionError: embedding size differs from the configured dimension.
        InvalidSearchParameterError: bad ``top_k``/threshold, non-finite values, or a
            zero-length vector with the cosine metric (similarity is undefined).
    """
    if not isinstance(top_k, int) or isinstance(top_k, bool) or not 1 <= top_k <= MAX_TOP_K:
        raise InvalidSearchParameterError(f"top_k must be an integer between 1 and {MAX_TOP_K}")
    if not isinstance(similarity_threshold, (int, float)) or not math.isfinite(similarity_threshold):
        raise InvalidSearchParameterError("similarity_threshold must be a finite number")

    vector = validate_embedding(query_embedding)
    if metric is DistanceMetric.COSINE and not any(vector):
        raise InvalidSearchParameterError("Cosine similarity is undefined for a zero vector")

    column = DocumentChunk.embedding
    distance_expr = {
        DistanceMetric.COSINE: column.cosine_distance(vector),
        DistanceMetric.L2: column.l2_distance(vector),
        DistanceMetric.INNER_PRODUCT: column.max_inner_product(vector),
    }[metric].label("distance")

    stmt = (
        select(DocumentChunk, KnowledgeDocument, distance_expr)
        .join(KnowledgeDocument, KnowledgeDocument.id == DocumentChunk.document_id)
        .order_by(distance_expr)
        .limit(top_k)
    )
    if only_completed_documents:
        stmt = stmt.where(
            KnowledgeDocument.ingestion_status == IngestionStatus.COMPLETED,
            KnowledgeDocument.is_current.is_(True),
        )
    if document_ids is not None:
        stmt = stmt.where(KnowledgeDocument.id.in_(list(document_ids)))
    if category is not None:
        stmt = stmt.where(KnowledgeDocument.category == category)
    if visibilities is not None:
        stmt = stmt.where(KnowledgeDocument.visibility.in_(list(visibilities)))
    if embedding_model is not None:
        stmt = stmt.where(DocumentChunk.meta["embedding_model"].astext == embedding_model)

    def _run(active: Session) -> list[SimilarChunk]:
        # Filters are applied after the HNSW index scan; iterative scanning keeps going
        # until enough rows survive them, instead of silently returning fewer.
        active.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
        # psycopg prepares repeated statements; PostgreSQL's generic plan does not know
        # LIMIT and falls back to scanning every row, so always plan with real values.
        active.execute(text("SET LOCAL plan_cache_mode = force_custom_plan"))
        active.execute(text(f"SET LOCAL hnsw.ef_search = {EF_SEARCH}"))
        hits: list[SimilarChunk] = []
        for chunk, document, distance in active.execute(stmt):
            similarity = _similarity(metric, float(distance))
            if similarity < similarity_threshold:
                continue  # rows are distance-ordered, but filtering is cheap and keeps this simple
            hits.append(
                SimilarChunk(
                    chunk_id=chunk.id,
                    document_id=document.id,
                    document_name=document.document_name,
                    original_filename=document.original_filename,
                    chunk_index=chunk.chunk_index,
                    chunk_content=chunk.chunk_content,
                    metadata=dict(chunk.meta or {}),
                    source=document.source,
                    distance=float(distance),
                    similarity=similarity,
                )
            )
        return hits

    if session is not None:
        return _run(session)
    with session_scope() as own_session:
        return _run(own_session)
