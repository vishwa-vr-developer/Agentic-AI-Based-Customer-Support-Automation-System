"""Data structures of the RAG pipeline and its fixed customer-facing messages."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import DocumentVisibility, IngestionStatus

NOT_FOUND_MESSAGE = (
    "I couldn't find information about this in our help documents, so I can't give you a reliable "
    "answer. Could you rephrase or add some detail? You can also ask to speak with our support team."
)
UNAVAILABLE_ANSWER = (
    "I can't search our help documents right now, so I can't give you a reliable answer. "
    "Please try again shortly or ask to speak with our support team."
)


class FileType(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    TXT = "txt"
    MARKDOWN = "md"
    CSV = "csv"


# ------------------------------------------------------------------ ingestion
@dataclass(frozen=True)
class Section:
    """A piece of extracted text with its location in the source document."""

    text: str
    page_number: int | None = None
    section_title: str | None = None


@dataclass(frozen=True)
class Chunk:
    index: int
    content: str
    page_number: int | None = None
    section_title: str | None = None


@dataclass(frozen=True)
class ProcessedDocument:
    file_type: FileType
    chunks: list[Chunk]


class IngestionResult(BaseModel):
    document_id: uuid.UUID
    document_name: str
    status: IngestionStatus
    duplicate: bool = False
    version: int = 1
    visibility: DocumentVisibility = DocumentVisibility.INTERNAL
    chunk_count: int = 0
    embeddings_generated: int = 0
    embeddings_reused: int = 0
    error: str | None = None


class VectorIndexStatus(BaseModel):
    index_exists: bool
    column_dimension: int | None
    configured_dimension: int
    total_chunks: int
    searchable_chunks: int
    chunks_by_embedding_model: dict[str, int] = Field(default_factory=dict)


# ------------------------------------------------------------------ retrieval
class RetrievalFilters(BaseModel):
    """Search restrictions. Visibility defaults to PUBLIC, so internal documents are
    only ever searched when trusted server code asks for them explicitly."""

    model_config = ConfigDict(extra="forbid")

    category: str | None = None
    document_ids: list[uuid.UUID] | None = None
    visibilities: list[DocumentVisibility] = Field(
        default_factory=lambda: [DocumentVisibility.PUBLIC], min_length=1
    )


class RetrievedChunk(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    chunk_index: int
    chunk_content: str
    document_name: str
    source: str | None = None
    page_number: int | None = None
    section_title: str | None = None
    similarity_score: float
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def label(self) -> str:
        """Customer-safe citation: document name, section and page (no paths or ids)."""
        label = self.document_name
        if self.section_title and self.section_title != self.document_name:
            label += f" - {self.section_title}"
        if self.page_number:
            label += f" (p. {self.page_number})"
        return label


class RetrievalStatus(StrEnum):
    SUCCESS = "SUCCESS"
    NO_RELEVANT_DOCUMENTS = "NO_RELEVANT_DOCUMENTS"
    FAILED = "FAILED"
    DISABLED = "DISABLED"


class EvidenceLevel(StrEnum):
    """A heuristic about how well an answer is supported; not a probability."""

    HIGH = "HIGH"
    MODERATE = "MODERATE"
    LOW = "LOW"
    NONE = "NONE"


class RagAnswer(BaseModel):
    answer: str
    retrieved_sources: list[RetrievedChunk] = Field(default_factory=list)
    cited_sources: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    evidence: EvidenceLevel
    retrieval_status: RetrievalStatus
    requires_human_review: bool
