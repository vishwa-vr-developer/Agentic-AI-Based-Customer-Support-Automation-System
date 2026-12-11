"""RAG settings (``RAG_*`` environment variables / root ``.env``).

The embedding model and dimension are NOT here: they belong to the Gemini and database
settings (``GEMINI_EMBEDDING_MODEL``, ``EMBEDDING_DIMENSION``).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.database.config import PROJECT_ROOT


class RagSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_prefix="RAG_",
        case_sensitive=False,
        extra="ignore",
    )

    enabled: bool = True

    # retrieval
    top_k: int = Field(default=5, ge=1, le=20)
    # Cosine SIMILARITY (1 - cosine distance): higher is closer. Calibrate with
    # scripts/evaluate_rag.py; 0.70 has not been measured against real embeddings.
    similarity_threshold: float = Field(default=0.70, ge=-1.0, le=1.0)
    reranking_enabled: bool = False
    max_context_chunks: int = Field(default=5, ge=1, le=20)
    max_context_chars: int = Field(default=12_000, ge=4_000, le=100_000)

    # chunking (characters)
    chunk_size: int = Field(default=1000, ge=200, le=4000)
    chunk_overlap: int = Field(default=200, ge=0, le=1000)

    # ingestion limits
    max_file_mb: int = Field(default=10, ge=1, le=100)
    max_pages: int = Field(default=500, ge=1, le=5000)
    max_chunks_per_document: int = Field(default=2000, ge=1, le=20_000)
    storage_dir: Path = PROJECT_ROOT / "knowledge_base" / "uploads"

    @model_validator(mode="after")
    def _check(self) -> RagSettings:
        if self.chunk_overlap >= self.chunk_size / 2:
            raise ValueError("RAG_CHUNK_OVERLAP must be less than half of RAG_CHUNK_SIZE")
        if not self.storage_dir.is_absolute():
            self.storage_dir = PROJECT_ROOT / self.storage_dir
        return self

    @property
    def max_file_bytes(self) -> int:
        return self.max_file_mb * 1024 * 1024


@lru_cache
def get_rag_settings() -> RagSettings:
    return RagSettings()
