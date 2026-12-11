"""Knowledge-base document lifecycle: ingest, replace, re-ingest, delete.

Guarantees:

* a document is COMPLETED only after every chunk and embedding was committed, in the
  same transaction;
* a failed re-ingestion or replacement leaves the previous version searchable;
* identical content (SHA-256) never creates a second record;
* only an active ADMIN user may change the knowledge base. Authentication (Phase 7)
  must supply ``actor_id`` from the session, never from request data.

Extraction happens before anything is stored, so an unreadable file leaves no record.
"""

from __future__ import annotations

import hashlib
import logging
import os
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import (
    AppError,
    ConfigurationError,
    DocumentNotFoundError,
    DocumentValidationError,
    KnowledgeAccessError,
)
from app.database.connection import safe_error
from app.database.session import get_session_factory
from app.models import DocumentVisibility, IngestionStatus, KnowledgeDocument, User, UserRole
from app.rag.config import RagSettings, get_rag_settings
from app.rag.document_loader import safe_filename
from app.rag.document_processor import process_document
from app.rag.embedding_manager import EmbeddingManager
from app.rag.schemas import IngestionResult, ProcessedDocument
from app.rag.vector_store import VectorStore

logger = logging.getLogger(__name__)

STALE_PROCESSING = timedelta(minutes=15)  # a PROCESSING row this old was abandoned


def file_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class IngestionService:
    def __init__(
        self,
        session_factory: Callable[[], Session] | None = None,
        embeddings: EmbeddingManager | None = None,
        settings: RagSettings | None = None,
        store: VectorStore | None = None,
    ) -> None:
        self._factory = session_factory or get_session_factory()
        self.embeddings = embeddings or EmbeddingManager()
        self.settings = settings or get_rag_settings()
        self.store = store or VectorStore()

    # ------------------------------------------------------------ public API
    def ingest(
        self,
        data: bytes,
        filename: str,
        *,
        actor_id: uuid.UUID,
        document_name: str | None = None,
        source: str | None = None,
        category: str | None = None,
        visibility: DocumentVisibility = DocumentVisibility.INTERNAL,
        mime_type: str | None = None,
    ) -> IngestionResult:
        """Add a document. Identical content that is already ingested is a no-op.

        Raises:
            KnowledgeAccessError: ``actor_id`` is not an active administrator.
            DocumentValidationError: the file is unacceptable (nothing was stored).

        Failures after that point are returned as a FAILED result with a safe message.
        """
        self._authorize(actor_id)
        processed = process_document(data, filename, self.settings, mime_type=mime_type)
        name = safe_filename(filename)
        attributes = {
            "document_name": (document_name or Path(name).stem).strip()[:255],
            "source": source[:255] if source else None,
            "category": category[:100] if category else None,
            "visibility": visibility,
        }
        digest = file_sha256(data)

        with self._factory() as session:
            existing = self._by_hash(session, digest)
            if existing is not None:
                finished = existing.ingestion_status is IngestionStatus.COMPLETED and existing.is_current
                if finished or self._in_progress(existing):
                    return self._result(session, existing, duplicate=True)
                replaces = None
                if not existing.is_current:  # an old version or an unfinished replacement
                    replaces = self._replacement_target(session, existing)
                document_id = existing.id
        if existing is not None:
            if existing.ingestion_status is not IngestionStatus.COMPLETED:
                self._update(document_id, **attributes)
            return self._process(document_id, processed, data, replaces=replaces)

        document_id = self._create(digest, name, processed, actor_id, attributes, replaces=None)
        if document_id is None:  # another process inserted the same content meanwhile
            with self._factory() as session:
                return self._result(session, self._by_hash(session, digest), duplicate=True)
        return self._process(document_id, processed, data, replaces=None)

    def ingest_path(self, path: Path, *, actor_id: uuid.UUID, **options) -> IngestionResult:
        if path.stat().st_size > self.settings.max_file_bytes:
            raise DocumentValidationError(f"The file exceeds the {self.settings.max_file_mb} MB limit")
        return self.ingest(path.read_bytes(), path.name, actor_id=actor_id, **options)

    def replace_document(
        self, document_id: uuid.UUID, data: bytes, filename: str, *, actor_id: uuid.UUID
    ) -> IngestionResult:
        """Publish a new version. The old one stays searchable until the new one is complete,
        then is kept as history without chunks."""
        self._authorize(actor_id)
        processed = process_document(data, filename, self.settings)
        digest = file_sha256(data)
        with self._factory() as session:
            old = self._require(session, document_id)
            if not old.is_current:
                raise DocumentValidationError("Only the current version of a document can be replaced")
            if old.file_hash == digest:
                return self._result(session, old, duplicate=True)
            attributes = {
                "document_name": old.document_name,
                "source": old.source,
                "category": old.category,
                "visibility": old.visibility,
            }
            same = self._by_hash(session, digest)
            if same is not None:
                if same.is_current and same.ingestion_status is IngestionStatus.COMPLETED:
                    raise DocumentValidationError("This content already exists as another document")
                if self._in_progress(same):
                    return self._result(session, same, duplicate=True)
                new_id = same.id
        if same is None:
            new_id = self._create(
                digest, safe_filename(filename), processed, actor_id, attributes, replaces=document_id
            )
            if new_id is None:
                raise DocumentValidationError("This content is being added by another process")
        return self._process(new_id, processed, data, replaces=document_id)

    def reingest_document(self, document_id: uuid.UUID, *, actor_id: uuid.UUID) -> IngestionResult:
        """Re-chunk and re-embed from the stored file (after changing chunking or model).
        Embeddings of unchanged chunks are reused."""
        self._authorize(actor_id)
        with self._factory() as session:
            document = self._require(session, document_id)
            if not document.is_current:
                raise DocumentValidationError("Only the current version of a document can be re-ingested")
            path = self._file_path(document.storage_path)
            digest = document.file_hash
        if not path.is_file():
            raise DocumentNotFoundError("The stored file of this document is missing")
        data = path.read_bytes()
        if file_sha256(data) != digest:
            raise DocumentValidationError("The stored file no longer matches its recorded hash")
        processed = process_document(data, path.name, self.settings)
        return self._process(document_id, processed, data, replaces=None)

    def delete_document(self, document_id: uuid.UUID, *, actor_id: uuid.UUID) -> None:
        """Delete one document and its chunks, then its stored file."""
        self._authorize(actor_id)
        with self._factory() as session, session.begin():
            document = self._require(session, document_id)
            path = self._file_path(document.storage_path)
            session.delete(document)  # chunks cascade in the database
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Stored file could not be removed: %s", type(exc).__name__)
        logger.info("Knowledge document %s deleted", document_id)

    def set_visibility(
        self, document_id: uuid.UUID, visibility: DocumentVisibility, *, actor_id: uuid.UUID
    ) -> None:
        """Publish a document to customers (PUBLIC) or withdraw it (INTERNAL)."""
        self._authorize(actor_id)
        self._update(document_id, visibility=visibility)
        logger.info("Knowledge document %s is now %s", document_id, visibility.value)

    def find_current_by_source(self, source: str) -> uuid.UUID | None:
        with self._factory() as session:
            document = self._current_by_source(session, source)
            return document.id if document else None

    # -------------------------------------------------------------- internals
    def _authorize(self, actor_id: uuid.UUID) -> None:
        with self._factory() as session:
            user = session.get(User, actor_id)
            if user is None or user.role is not UserRole.ADMIN or not user.is_active:
                raise KnowledgeAccessError("Only an active administrator can manage the knowledge base")

    def _file_path(self, storage_path: str) -> Path:
        root = self.settings.storage_dir.resolve()
        path = (root / storage_path).resolve()
        if not path.is_relative_to(root):
            raise DocumentValidationError("Invalid storage path")
        return path

    def _store_file(self, storage_path: str, data: bytes) -> None:
        path = self._file_path(storage_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".part")
        temporary.write_bytes(data)
        os.replace(temporary, path)

    @staticmethod
    def _require(session: Session, document_id: uuid.UUID) -> KnowledgeDocument:
        document = session.get(KnowledgeDocument, document_id)
        if document is None:
            raise DocumentNotFoundError("The knowledge document does not exist")
        return document

    @staticmethod
    def _by_hash(session: Session, digest: str) -> KnowledgeDocument | None:
        return session.scalar(select(KnowledgeDocument).where(KnowledgeDocument.file_hash == digest))

    @staticmethod
    def _current_by_source(session: Session, source: str | None) -> KnowledgeDocument | None:
        if not source:
            return None
        return session.scalar(
            select(KnowledgeDocument)
            .where(KnowledgeDocument.source == source, KnowledgeDocument.is_current.is_(True))
            .order_by(KnowledgeDocument.document_version.desc())
            .limit(1)
        )

    def _replacement_target(self, session: Session, document: KnowledgeDocument) -> uuid.UUID | None:
        """Which current document a non-current row must supersede when it is processed."""
        current = self._current_by_source(session, document.source)
        if current is None and document.replaces_document_id:
            candidate = session.get(KnowledgeDocument, document.replaces_document_id)
            current = candidate if candidate and candidate.is_current else None
        return current.id if current else None

    @staticmethod
    def _in_progress(document: KnowledgeDocument) -> bool:
        return (
            document.ingestion_status is IngestionStatus.PROCESSING
            and datetime.now(UTC) - document.updated_at < STALE_PROCESSING
        )

    def _result(
        self, session: Session, document: KnowledgeDocument, *, duplicate: bool = False
    ) -> IngestionResult:
        return IngestionResult(
            document_id=document.id,
            document_name=document.document_name,
            status=document.ingestion_status,
            duplicate=duplicate,
            version=document.document_version,
            visibility=document.visibility,
            chunk_count=self.store.count_document_chunks(session, document.id),
            error=document.ingestion_error,
        )

    def _update(self, document_id: uuid.UUID, **values) -> None:
        with self._factory() as session, session.begin():
            document = self._require(session, document_id)
            for name, value in values.items():
                setattr(document, name, value)

    def _create(
        self,
        digest: str,
        filename: str,
        processed: ProcessedDocument,
        actor_id: uuid.UUID,
        attributes: dict,
        *,
        replaces: uuid.UUID | None,
    ) -> uuid.UUID | None:
        """Insert a PENDING row. Returns None if the same content already exists."""
        document_id = uuid.uuid4()
        try:
            with self._factory() as session, session.begin():
                session.add(
                    KnowledgeDocument(
                        id=document_id,
                        original_filename=filename,
                        file_type=processed.file_type.value,
                        file_hash=digest,
                        storage_path=f"{document_id}.{processed.file_type.value}",  # generated name
                        uploaded_by=actor_id,
                        is_current=replaces is None,
                        replaces_document_id=replaces,
                        **attributes,
                    )
                )
        except IntegrityError:
            return None
        return document_id

    def _process(
        self,
        document_id: uuid.UUID,
        processed: ProcessedDocument,
        data: bytes,
        *,
        replaces: uuid.UUID | None,
    ) -> IngestionResult:
        try:
            with self._factory() as session, session.begin():
                document = self._require(session, document_id)
                already_searchable = (
                    document.ingestion_status is IngestionStatus.COMPLETED and document.is_current
                )
                if not already_searchable:
                    document.ingestion_status = IngestionStatus.PROCESSING
                    document.ingestion_error = None
                self._store_file(document.storage_path, data)
                name = document.document_name

            model = self.embeddings.model
            with self._factory() as session:
                existing = self.store.existing_embeddings(session, document_id, model)
                if replaces:
                    existing |= self.store.existing_embeddings(session, replaces, model)
            embedded = self.embeddings.embed_chunks(name, processed.chunks, existing)

            with self._factory() as session, session.begin():
                document = self._require(session, document_id)
                if replaces:
                    old = session.get(KnowledgeDocument, replaces, with_for_update=True)
                    if old is None or not old.is_current:
                        raise DocumentValidationError("The document being replaced changed meanwhile")
                    old.is_current = False
                    self.store.delete_document_chunks(session, old.id)
                    document.replaces_document_id = old.id
                    document.document_version = old.document_version + 1
                count = self.store.update_document_chunks(
                    session, document, processed.chunks, embedded, embedding_model=model
                )
                document.is_current = True
                document.ingestion_status = IngestionStatus.COMPLETED
                document.ingestion_error = None
                result = IngestionResult(
                    document_id=document.id,
                    document_name=document.document_name,
                    status=IngestionStatus.COMPLETED,
                    version=document.document_version,
                    visibility=document.visibility,
                    chunk_count=count,
                    embeddings_generated=embedded.generated,
                    embeddings_reused=embedded.reused,
                )
        except (AppError, SQLAlchemyError, OSError) as exc:
            return self._record_failure(document_id, exc)
        logger.info(
            "Ingested document %s: %d chunk(s), %d embedded, %d reused",
            document_id, result.chunk_count, result.embeddings_generated, result.embeddings_reused,
        )
        return result

    def _record_failure(self, document_id: uuid.UUID, exc: Exception) -> IngestionResult:
        """Mark FAILED, unless an earlier ingestion of this document is still searchable."""
        message = str(exc) if isinstance(exc, AppError) else "Storing the document failed"
        if isinstance(exc, ConfigurationError):  # names settings; this text reaches API clients
            message = "The AI service is not configured on the server"
        logger.error(
            "Ingestion of %s failed: %s",
            document_id, safe_error(exc) if isinstance(exc, SQLAlchemyError) else type(exc).__name__,
        )
        with self._factory() as session, session.begin():
            document = self._require(session, document_id)
            if document.ingestion_status is not IngestionStatus.COMPLETED:
                document.ingestion_status = IngestionStatus.FAILED
            document.ingestion_error = message[:500]
            return IngestionResult(
                document_id=document.id,
                document_name=document.document_name,
                status=IngestionStatus.FAILED,
                version=document.document_version,
                visibility=document.visibility,
                chunk_count=self.store.count_document_chunks(session, document.id),
                error=message[:500],
            )
