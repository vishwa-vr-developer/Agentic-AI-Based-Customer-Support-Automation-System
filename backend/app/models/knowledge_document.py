from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, String, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, str_enum
from app.models.enums import DocumentVisibility, IngestionStatus

if TYPE_CHECKING:
    from app.models.document_chunk import DocumentChunk
    from app.models.user import User


class KnowledgeDocument(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Metadata of an uploaded company document (RAG source)."""

    __tablename__ = "knowledge_documents"

    document_name: Mapped[str] = mapped_column(String(255), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_type: Mapped[str] = mapped_column(String(20), nullable=False)
    # SHA-256 hex digest of the file content; the unique constraint prevents duplicate ingestion.
    file_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    storage_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    ingestion_status: Mapped[IngestionStatus] = mapped_column(
        str_enum(IngestionStatus, "ingestion_status", 20),
        nullable=False,
        default=IngestionStatus.PENDING,
        server_default=IngestionStatus.PENDING.value,
    )
    uploaded_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    # Added in Phase 5 (migration b5a1c9d2e7f3).
    source: Mapped[str | None] = mapped_column(String(255))  # stable origin, e.g. "sample/faq.csv"
    category: Mapped[str | None] = mapped_column(String(100))
    visibility: Mapped[DocumentVisibility] = mapped_column(
        str_enum(DocumentVisibility, "document_visibility", 20),
        nullable=False,
        default=DocumentVisibility.INTERNAL,
        server_default=DocumentVisibility.INTERNAL.value,
    )
    document_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    # False for replaced versions (kept as history) and replacements that are not ready.
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    replaces_document_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("knowledge_documents.id", ondelete="SET NULL")
    )
    ingestion_error: Mapped[str | None] = mapped_column(String(500))  # safe message only

    uploader: Mapped[User] = relationship(back_populates="uploaded_documents")
    # Chunks are derived data: deleting a document removes them (enforced by the database).
    chunks: Mapped[list[DocumentChunk]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="DocumentChunk.chunk_index",
    )

    __table_args__ = (
        CheckConstraint("char_length(file_hash) = 64", name="file_hash_sha256_length"),
        Index("ix_knowledge_documents_status", "ingestion_status"),
        Index("ix_knowledge_documents_uploaded_by", "uploaded_by"),
        Index("ix_knowledge_documents_source", "source"),
        CheckConstraint("document_version >= 1", name="document_version_positive"),
    )

    def __repr__(self) -> str:
        return f"<KnowledgeDocument {self.document_name} {self.ingestion_status}>"
