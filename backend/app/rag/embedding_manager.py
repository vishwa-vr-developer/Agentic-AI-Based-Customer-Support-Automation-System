"""Embeds chunks and queries with the Phase 3 service, reusing unchanged vectors.

Retries, rate limits, batching (100 per request) and dimension validation are handled
by :class:`EmbeddingService`.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.rag.schemas import Chunk
from app.services.embedding_service import EmbeddingService, EmbeddingTask


def embedding_title(document_name: str, chunk: Chunk) -> str:
    return f"{document_name} - {chunk.section_title}" if chunk.section_title else document_name


def content_key(title: str, content: str) -> str:
    """Identifies an embedding input: the vector depends on both title and content."""
    return hashlib.sha256(f"{title}\x00{content}".encode()).hexdigest()


@dataclass(frozen=True)
class EmbeddedChunks:
    vectors: list[list[float]]
    keys: list[str]
    generated: int
    reused: int


class EmbeddingManager:
    def __init__(self, service: EmbeddingService | None = None) -> None:
        self.service = service or EmbeddingService()

    @property
    def model(self) -> str:
        return self.service.settings.require_embedding_model()

    def embed_chunks(
        self,
        document_name: str,
        chunks: Sequence[Chunk],
        existing: Mapping[str, list[float]] | None = None,
    ) -> EmbeddedChunks:
        """One vector per chunk. ``existing`` maps content keys to vectors of the SAME model."""
        existing = existing or {}
        titles = [embedding_title(document_name, c) for c in chunks]
        keys = [content_key(t, c.content) for t, c in zip(titles, chunks)]
        missing = [i for i, key in enumerate(keys) if key not in existing]
        new = self.service.generate_embeddings(
            [chunks[i].content for i in missing],
            task=EmbeddingTask.DOCUMENT,
            titles=[titles[i] for i in missing],
        )
        generated = dict(zip(missing, new, strict=True))
        vectors = [generated[i] if i in generated else existing[keys[i]] for i in range(len(chunks))]
        return EmbeddedChunks(vectors, keys, len(missing), len(chunks) - len(missing))

    def embed_query(self, query: str) -> list[float]:
        return self.service.generate_embedding(query, task=EmbeddingTask.QUERY)
