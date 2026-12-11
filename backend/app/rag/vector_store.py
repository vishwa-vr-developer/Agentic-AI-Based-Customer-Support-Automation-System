"""Chunk storage in the Phase 2 ``document_chunks`` table (PostgreSQL + pgvector).

Methods take a session and never commit: the caller owns the transaction, so replacing
a document's chunks is atomic.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.database.config import get_database_settings
from app.models import DocumentChunk, IngestionStatus, KnowledgeDocument
from app.rag.embedding_manager import EmbeddedChunks
from app.rag.schemas import Chunk, RetrievalFilters, RetrievedChunk, VectorIndexStatus
from app.services.vector_search import search_similar_documents, validate_embedding

HNSW_INDEX = "ix_document_chunks_embedding_hnsw"


class VectorStore:
    def add_document_chunks(
        self,
        session: Session,
        document: KnowledgeDocument,
        chunks: Sequence[Chunk],
        embedded: EmbeddedChunks,
        *,
        embedding_model: str,
    ) -> int:
        """Batch insert. The unique (document_id, chunk_index) constraint rejects repeats."""
        session.add_all(
            DocumentChunk(
                document_id=document.id,
                chunk_index=chunk.index,
                chunk_content=chunk.content,
                embedding=validate_embedding(vector),
                meta={
                    "document_id": str(document.id),
                    "chunk_index": chunk.index,
                    "document_name": document.document_name,
                    "source": document.source,
                    "category": document.category,
                    "page_number": chunk.page_number,
                    "section_title": chunk.section_title,
                    "file_type": document.file_type,
                    "document_version": document.document_version,
                    "embedding_model": embedding_model,
                    "content_key": key,
                },
            )
            for chunk, vector, key in zip(chunks, embedded.vectors, embedded.keys, strict=True)
        )
        session.flush()
        return len(chunks)

    def get_document_chunks(self, session: Session, document_id: uuid.UUID) -> list[DocumentChunk]:
        return list(
            session.scalars(
                select(DocumentChunk)
                .where(DocumentChunk.document_id == document_id)
                .order_by(DocumentChunk.chunk_index)
            )
        )

    def count_document_chunks(self, session: Session, document_id: uuid.UUID) -> int:
        return session.scalar(
            select(func.count()).select_from(DocumentChunk).where(DocumentChunk.document_id == document_id)
        )

    def delete_document_chunks(self, session: Session, document_id: uuid.UUID) -> int:
        return session.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
        ).rowcount

    def update_document_chunks(
        self,
        session: Session,
        document: KnowledgeDocument,
        chunks: Sequence[Chunk],
        embedded: EmbeddedChunks,
        *,
        embedding_model: str,
    ) -> int:
        """Replace all chunks of one document within the caller's transaction."""
        self.delete_document_chunks(session, document.id)
        return self.add_document_chunks(
            session, document, chunks, embedded, embedding_model=embedding_model
        )

    def existing_embeddings(
        self, session: Session, document_id: uuid.UUID, embedding_model: str
    ) -> dict[str, list[float]]:
        """Stored vectors reusable for unchanged content, keyed by content key."""
        return {
            chunk.meta["content_key"]: [float(x) for x in chunk.embedding]
            for chunk in self.get_document_chunks(session, document_id)
            if chunk.meta.get("embedding_model") == embedding_model and chunk.meta.get("content_key")
        }

    def search(
        self,
        session: Session,
        embedding: Sequence[float],
        *,
        top_k: int,
        similarity_threshold: float,
        filters: RetrievalFilters,
        embedding_model: str,
    ) -> list[RetrievedChunk]:
        """Cosine search; ``similarity_score`` is 1 - cosine distance (higher is closer)."""
        hits = search_similar_documents(
            embedding,
            top_k,
            similarity_threshold,
            document_ids=filters.document_ids,
            category=filters.category,
            visibilities=filters.visibilities,
            embedding_model=embedding_model,
            session=session,
        )
        return [
            RetrievedChunk(
                chunk_id=h.chunk_id,
                document_id=h.document_id,
                chunk_index=h.chunk_index,
                chunk_content=h.chunk_content,
                document_name=h.document_name,
                source=h.source,
                page_number=h.metadata.get("page_number"),
                section_title=h.metadata.get("section_title"),
                similarity_score=h.similarity,
                metadata=h.metadata,
            )
            for h in hits
        ]

    def get_vector_index_status(self, session: Session) -> VectorIndexStatus:
        index = session.execute(
            text("SELECT to_regclass(:name) IS NOT NULL"), {"name": HNSW_INDEX}
        ).scalar()
        dimension = session.execute(
            text(
                "SELECT atttypmod FROM pg_attribute WHERE attrelid = to_regclass('document_chunks') "
                "AND attname = 'embedding'"
            )
        ).scalar()
        model = DocumentChunk.meta["embedding_model"].astext
        by_model = {
            name or "unknown": count
            for name, count in session.execute(select(model, func.count()).group_by(model))
        }
        searchable = session.scalar(
            select(func.count())
            .select_from(DocumentChunk)
            .join(KnowledgeDocument)
            .where(
                KnowledgeDocument.ingestion_status == IngestionStatus.COMPLETED,
                KnowledgeDocument.is_current.is_(True),
            )
        )
        return VectorIndexStatus(
            index_exists=bool(index),
            column_dimension=dimension,
            configured_dimension=get_database_settings().embedding_dimension,
            total_chunks=sum(by_model.values()),
            searchable_chunks=searchable,
            chunks_by_embedding_model=by_model,
        )
