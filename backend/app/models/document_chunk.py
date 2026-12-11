from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Text, UniqueConstraint, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, CreatedAtMixin, UUIDPrimaryKeyMixin
from app.database.config import get_database_settings

if TYPE_CHECKING:
    from app.models.knowledge_document import KnowledgeDocument

# The column dimension is fixed when the migration is generated. Generated embeddings
# must use exactly this dimension (Gemini ``output_dimensionality``); the health check
# compares this value with the dimension actually stored in PostgreSQL.
EMBEDDING_DIMENSION: int = get_database_settings().embedding_dimension

# HNSW parameters: m = graph connectivity, ef_construction = build-time search width.
HNSW_M = 16
HNSW_EF_CONSTRUCTION = 64


class DocumentChunk(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """A chunk of a knowledge document together with its pgvector embedding."""

    __tablename__ = "document_chunks"

    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("knowledge_documents.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSION), nullable=False)
    # See Message.meta: attribute ``meta`` maps to the ``metadata`` column.
    meta: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    document: Mapped[KnowledgeDocument] = relationship(back_populates="chunks")

    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="uq_document_chunks_document_id_chunk_index"),
        CheckConstraint("chunk_index >= 0", name="chunk_index_non_negative"),
        # Cosine-distance HNSW index. HNSW needs no training data (works on an empty
        # table, unlike IVFFlat) and gives better recall/latency for this data volume.
        Index(
            "ix_document_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": HNSW_M, "ef_construction": HNSW_EF_CONSTRUCTION},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    def __repr__(self) -> str:
        return f"<DocumentChunk {self.document_id}#{self.chunk_index}>"
