"""Read access to knowledge documents. Changes go through the ingestion service."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import DocumentChunk, KnowledgeDocument
from app.repositories.paging import ordering, paginate


def get(session: Session, document_id: uuid.UUID) -> KnowledgeDocument | None:
    return session.get(KnowledgeDocument, document_id)


def page(
    session: Session, *, include_history: bool, page: int, page_size: int, newest_first: bool = True
) -> tuple[list[KnowledgeDocument], int]:
    query = select(KnowledgeDocument)
    if not include_history:
        query = query.where(KnowledgeDocument.is_current.is_(True))
    order_by = ordering(newest_first, KnowledgeDocument.created_at, KnowledgeDocument.id)
    return paginate(session, query, order_by, page=page, page_size=page_size)


def chunk_counts(session: Session, document_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    rows = session.execute(
        select(DocumentChunk.document_id, func.count(DocumentChunk.id))
        .where(DocumentChunk.document_id.in_(document_ids))
        .group_by(DocumentChunk.document_id)
    )
    return dict(rows.all())
