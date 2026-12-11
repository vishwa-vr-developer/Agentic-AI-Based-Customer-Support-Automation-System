"""RAG test doubles.

``lexical_embeddings`` replaces only the network call of the real ``EmbeddingService``
with a hashed bag-of-words vector, so texts sharing words are similar. It makes ranking
behaviour testable; it is NOT an embedding model and says nothing about Gemini quality.
"""

from __future__ import annotations

import hashlib
import math
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from sqlalchemy.orm import Session

from app.rag.config import RagSettings
from app.rag.embedding_manager import EmbeddingManager
from app.rag.ingestion_service import IngestionService
from app.rag.retrieval_service import RetrievalService, create_retrieval_service
from app.services.embedding_service import EmbeddingService
from tests.fixtures import ai_fakes

DIMENSION = 768
THRESHOLD = 0.2  # calibrated for the lexical stand-in only
_STOPWORDS = set(
    "a an and are as at be been but by can do does for from how i if in is it its me my of on "
    "or our that the their this to we what when which will with within you your".split()
)


def vectorise(text: str) -> list[float]:
    text = re.sub(r"^(task: search result \| query: |title: .*? \| text: )", "", text, flags=re.S)
    vector = [0.0] * DIMENSION
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if word not in _STOPWORDS:
            stem = word[:5]  # crude: "returned" ~ "return"
            vector[int(hashlib.sha256(stem.encode()).hexdigest(), 16) % DIMENSION] += 1.0
    if not any(vector):
        vector[0] = 1.0
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector]


def lexical_embeddings(**settings_overrides: Any) -> tuple[EmbeddingManager, MagicMock]:
    client = MagicMock()
    client.models.embed_content.side_effect = lambda *, model, contents, config: ai_fakes.embeddings(
        *[vectorise(c.parts[0].text) for c in contents]
    )
    service = EmbeddingService(
        ai_fakes.settings(**settings_overrides), client=client, dimension=DIMENSION, sleep=lambda _: None
    )
    return EmbeddingManager(service), client


def embedded_texts(client: MagicMock) -> int:
    return sum(len(c.kwargs["contents"]) for c in client.models.embed_content.call_args_list)


def rag_settings(storage: Path, **overrides: Any) -> RagSettings:
    values: dict[str, Any] = {"similarity_threshold": THRESHOLD, "storage_dir": storage}
    return RagSettings(_env_file=None, **(values | overrides))


@dataclass
class KnowledgeBase:
    """A knowledge base inside one rolled-back database transaction."""

    factory: Callable[[], Session]
    admin_id: uuid.UUID
    settings: RagSettings
    embeddings: EmbeddingManager
    client: MagicMock
    ingestion: IngestionService

    def retrieval(self, **setting_overrides: Any) -> RetrievalService:
        settings = self.settings.model_copy(update=setting_overrides)
        return create_retrieval_service(
            settings=settings, embeddings=self.embeddings, session_factory=self.factory
        )


def make_pdf(*pages: str) -> bytes:
    """A minimal valid PDF with one line of Helvetica text per input line."""
    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b""]
    objects[2] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    kids = []
    for text in pages:
        lines = [line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for line in text.split("\n")]
        stream = ("BT /F1 12 Tf 72 720 Td " + " 0 -16 Td ".join(f"({line}) Tj" for line in lines) + " ET").encode()
        content_id = len(objects) + 1
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % content_id
        )
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()

    output = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(output)
    output += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    output += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    output += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(output)
