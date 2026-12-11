"""Knowledge-base access for the API: a thin layer over the Phase 5 ingestion and
retrieval services, plus read-only document listings. Storage paths and file hashes are
never returned."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.exceptions import DocumentNotFoundError
from app.database.session import session_scope
from app.models import KnowledgeDocument
from app.repositories import document_repository


def _view(document: KnowledgeDocument, chunk_count: int) -> dict[str, Any]:
    return {
        "document_id": str(document.id),
        "document_name": document.document_name,
        "original_filename": document.original_filename,
        "file_type": document.file_type,
        "status": document.ingestion_status.value,
        "visibility": document.visibility.value,
        "category": document.category,
        "version": document.document_version,
        "is_current": document.is_current,
        "chunk_count": chunk_count,
        "error": document.ingestion_error,
        "uploaded_by": str(document.uploaded_by),
        "created_at": document.created_at.isoformat(),
    }


def list_documents(
    factory: Callable[[], Session], *, include_history: bool, page: int, page_size: int, newest_first: bool
) -> dict[str, Any]:
    with session_scope(factory) as session:
        documents, total = document_repository.page(
            session, include_history=include_history,
            page=page, page_size=page_size, newest_first=newest_first,
        )
        counts = document_repository.chunk_counts(session, [d.id for d in documents])
        items = [_view(d, counts.get(d.id, 0)) for d in documents]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def get_document(factory: Callable[[], Session], document_id: uuid.UUID) -> dict[str, Any]:
    with session_scope(factory) as session:
        document = document_repository.get(session, document_id)
        if document is None:
            raise DocumentNotFoundError("The knowledge document does not exist")
        return _view(document, document_repository.chunk_counts(session, [document.id]).get(document.id, 0))
