"""Gemini embeddings sized for the ``document_chunks.embedding`` pgvector column.

The two supported model families take the retrieval task differently:

* ``gemini-embedding-2``: no ``task_type``; the task is a prefix in the text, and every
  text must be its own ``Content`` (a plain list is merged into ONE embedding).
* ``gemini-embedding-001``: ``task_type`` parameter, list of strings.

Vectors are always L2-normalised (required by 001 below 3072 dimensions, harmless
otherwise). Vectors from different models are NOT comparable: changing the model means
re-embedding every stored chunk.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable, Sequence
from enum import StrEnum

from google import genai
from google.genai import types

from app.core.exceptions import (
    EmbeddingDimensionError,
    GeminiModelError,
    GeminiResponseValidationError,
    InvalidInputError,
)
from app.core.gemini_config import GeminiSettings, get_gemini_settings
from app.database.config import get_database_settings
from app.services.gemini_client import call_with_retry, create_gemini_client, get_gemini_client

logger = logging.getLogger(__name__)

MAX_BATCH_SIZE = 100


class EmbeddingTask(StrEnum):
    DOCUMENT = "document"
    QUERY = "query"


class _Family(StrEnum):
    PREFIX = "prefix"
    TASK_TYPE = "task_type"


def _family(model: str) -> _Family:
    name = model.removeprefix("models/")
    if name.startswith("gemini-embedding-2"):
        return _Family.PREFIX
    if name.startswith("gemini-embedding-001"):
        return _Family.TASK_TYPE
    raise GeminiModelError(
        "Unsupported embedding model: use a gemini-embedding-2 or gemini-embedding-001 model"
    )


class EmbeddingService:
    def __init__(
        self,
        settings: GeminiSettings | None = None,
        client: genai.Client | None = None,
        dimension: int | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings or get_gemini_settings()
        self._client = client
        self._own_settings = settings is not None
        self._dimension = dimension or get_database_settings().embedding_dimension
        self._sleep = sleep

    @property
    def client(self) -> genai.Client:
        if self._client is None:
            self._client = create_gemini_client(self.settings) if self._own_settings else get_gemini_client()
        return self._client

    def get_embedding_dimension(self) -> int:
        """Dimension requested from Gemini; equal to the pgvector column width."""
        return self._dimension

    def validate_embedding_dimension(self, embedding: Sequence[float]) -> list[float]:
        """Return ``embedding`` as floats, or raise if its size or values are unusable."""
        values = [float(x) for x in embedding]
        if len(values) != self._dimension:
            raise EmbeddingDimensionError(
                f"Embedding has {len(values)} dimensions but the database column uses {self._dimension}"
            )
        if not all(math.isfinite(x) for x in values):
            raise GeminiResponseValidationError("The embedding contains non-finite values")
        return values

    def _normalise(self, embedding: Sequence[float]) -> list[float]:
        values = self.validate_embedding_dimension(embedding)
        norm = math.sqrt(sum(x * x for x in values))
        if norm == 0:
            raise GeminiResponseValidationError("The embedding is a zero vector")
        return [x / norm for x in values]

    def _request(
        self, model: str, texts: Sequence[str], task: EmbeddingTask, titles: Sequence[str | None]
    ) -> tuple[list[object], types.EmbedContentConfig]:
        if _family(model) is _Family.PREFIX:
            if task is EmbeddingTask.QUERY:
                prepared = [f"task: search result | query: {t}" for t in texts]
            else:
                prepared = [f"title: {title or 'none'} | text: {t}" for t, title in zip(texts, titles)]
            contents: list[object] = [types.Content(parts=[types.Part(text=p)]) for p in prepared]
            return contents, types.EmbedContentConfig(output_dimensionality=self._dimension)
        task_type = "RETRIEVAL_QUERY" if task is EmbeddingTask.QUERY else "RETRIEVAL_DOCUMENT"
        return list(texts), types.EmbedContentConfig(
            output_dimensionality=self._dimension, task_type=task_type
        )

    def generate_embedding(
        self, text: str, *, task: EmbeddingTask = EmbeddingTask.QUERY, title: str | None = None
    ) -> list[float]:
        """Embed one text (defaults to the query side of retrieval)."""
        return self.generate_embeddings([text], task=task, titles=[title])[0]

    def generate_embeddings(
        self,
        texts: Sequence[str],
        *,
        task: EmbeddingTask = EmbeddingTask.DOCUMENT,
        titles: Sequence[str | None] | None = None,
    ) -> list[list[float]]:
        """Embed several texts, one vector per text, in input order."""
        if isinstance(texts, str):
            raise InvalidInputError("Pass a list of texts (or use generate_embedding)")
        items = list(texts)
        if not items:
            return []
        if any(not isinstance(t, str) or not t.strip() for t in items):
            raise InvalidInputError("Texts to embed must be non-empty strings")
        labels = list(titles) if titles is not None else [None] * len(items)
        if len(labels) != len(items):
            raise InvalidInputError("titles must have the same length as texts")

        model = self.settings.require_embedding_model()
        vectors: list[list[float]] = []
        started = time.perf_counter()
        for start in range(0, len(items), MAX_BATCH_SIZE):
            batch = items[start : start + MAX_BATCH_SIZE]
            contents, config = self._request(model, batch, task, labels[start : start + MAX_BATCH_SIZE])
            client = self.client
            response, _ = call_with_retry(
                lambda: client.models.embed_content(model=model, contents=contents, config=config),
                description=f"embed_content[{model}]",
                max_retries=self.settings.gemini_max_retries,
                sleep=self._sleep,
            )
            embeddings = response.embeddings or []
            if len(embeddings) != len(batch):
                raise GeminiResponseValidationError(
                    f"Expected {len(batch)} embeddings but received {len(embeddings)}"
                )
            vectors.extend(self._normalise(e.values or []) for e in embeddings)

        logger.info(
            "embed_content[%s] ok: %d vector(s) dim=%d task=%s in %.0fms",
            model, len(vectors), self._dimension, task.value, (time.perf_counter() - started) * 1000,
        )
        return vectors
