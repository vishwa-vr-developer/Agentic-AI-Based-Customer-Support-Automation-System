"""Validate -> extract -> clean -> chunk. Purely local: no database or API calls."""

from __future__ import annotations

from app.core.exceptions import DocumentExtractionError, DocumentValidationError
from app.rag.chunker import chunk_sections
from app.rag.config import RagSettings
from app.rag.document_loader import load_document, validate_upload
from app.rag.schemas import ProcessedDocument, Section
from app.rag.text_cleaner import clean_text


def process_document(
    data: bytes, filename: str, settings: RagSettings, *, mime_type: str | None = None
) -> ProcessedDocument:
    """Turn raw file bytes into chunks.

    Raises:
        DocumentValidationError / DocumentExtractionError: with a message safe to show.
    """
    file_type = validate_upload(data, filename, max_bytes=settings.max_file_bytes, mime_type=mime_type)
    sections = [
        Section(clean_text(s.text), s.page_number, clean_text(s.section_title or "") or None)
        for s in load_document(data, file_type, max_pages=settings.max_pages)
    ]
    chunks = chunk_sections(
        sections, chunk_size=settings.chunk_size, chunk_overlap=settings.chunk_overlap
    )
    if not chunks:
        raise DocumentExtractionError("No extractable text was found")
    if len(chunks) > settings.max_chunks_per_document:
        raise DocumentValidationError("The document is too large to ingest; split it into smaller files")
    return ProcessedDocument(file_type=file_type, chunks=chunks)
