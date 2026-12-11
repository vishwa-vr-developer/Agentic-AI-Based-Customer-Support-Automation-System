"""EmbeddingService with mocked responses (no vectors here are real embeddings)."""

from __future__ import annotations

import math
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.core.exceptions import (
    EmbeddingDimensionError,
    GeminiModelError,
    GeminiResponseValidationError,
    GeminiServiceUnavailableError,
    InvalidInputError,
)
from app.database.config import get_database_settings
from app.models.document_chunk import DocumentChunk
from app.services.embedding_service import EmbeddingService, EmbeddingTask
from tests.fixtures import ai_fakes as fake

DIM = 768


def vector(*head: float) -> list[float]:
    return list(head) + [0.0] * (DIM - len(head))


def make(*results, **overrides) -> tuple[EmbeddingService, MagicMock]:
    client = MagicMock()
    client.models.embed_content.side_effect = list(results)
    service = EmbeddingService(fake.settings(**overrides), client=client, dimension=DIM, sleep=lambda _: None)
    return service, client


def test_dimension_matches_phase2_column_and_migration() -> None:
    migrations = Path(__file__).resolve().parents[2] / "alembic" / "versions"
    found = {int(d) for f in migrations.glob("*.py") for d in re.findall(r"VECTOR\(dim=(\d+)\)", f.read_text())}
    assert found == {DIM}
    assert DocumentChunk.__table__.c.embedding.type.dim == DIM
    assert get_database_settings().embedding_dimension == DIM
    assert EmbeddingService(fake.settings()).get_embedding_dimension() == DIM


def test_single_embedding_is_normalised_and_requests_configured_dimension() -> None:
    service, client = make(fake.embeddings(vector(3.0, 4.0)))
    result = service.generate_embedding("where is my order?")
    assert len(result) == DIM and result[:2] == pytest.approx([0.6, 0.8])
    assert math.fsum(x * x for x in result) == pytest.approx(1.0)
    assert client.models.embed_content.call_args.kwargs["config"].output_dimensionality == DIM


def test_embedding_2_uses_prefixes_and_one_content_per_text() -> None:
    service, client = make(fake.embeddings(vector(1.0), vector(0.0, 1.0)), fake.embeddings(vector(1.0)))
    service.generate_embeddings(["alpha", "beta"], titles=["Returns", None])
    kwargs = client.models.embed_content.call_args.kwargs
    assert [c.parts[0].text for c in kwargs["contents"]] == [
        "title: Returns | text: alpha",
        "title: none | text: beta",
    ]
    assert kwargs["config"].task_type is None
    service.generate_embedding("gamma", task=EmbeddingTask.QUERY)
    query = client.models.embed_content.call_args.kwargs["contents"]
    assert query[0].parts[0].text == "task: search result | query: gamma"


def test_embedding_001_uses_task_type() -> None:
    service, client = make(fake.embeddings(vector(1.0)), gemini_embedding_model="gemini-embedding-001")
    service.generate_embeddings(["alpha"])
    kwargs = client.models.embed_content.call_args.kwargs
    assert kwargs["contents"] == ["alpha"] and kwargs["config"].task_type == "RETRIEVAL_DOCUMENT"


def test_unknown_embedding_model_is_rejected() -> None:
    service, client = make(gemini_embedding_model="text-embedding-unknown")
    with pytest.raises(GeminiModelError):
        service.generate_embedding("x")
    client.models.embed_content.assert_not_called()


def test_large_inputs_are_batched_in_order() -> None:
    service, client = make(fake.embeddings(*[vector(1.0)] * 100), fake.embeddings(*[vector(0.0, 1.0)] * 50))
    result = service.generate_embeddings([f"t{i}" for i in range(150)])
    assert len(result) == 150 and client.models.embed_content.call_count == 2
    assert result[0][0] == 1.0 and result[149][1] == 1.0


@pytest.mark.parametrize("bad", [[""], ["ok", "   "], "a plain string"])
def test_empty_or_invalid_inputs_are_rejected(bad) -> None:
    service, client = make()
    with pytest.raises(InvalidInputError):
        service.generate_embeddings(bad)
    client.models.embed_content.assert_not_called()


def test_empty_list_returns_empty_list() -> None:
    service, client = make()
    assert service.generate_embeddings([]) == []
    client.models.embed_content.assert_not_called()


def test_wrong_dimension_from_model_is_rejected() -> None:
    service, _ = make(fake.embeddings([0.1] * 3072))
    with pytest.raises(EmbeddingDimensionError, match="3072"):
        service.generate_embedding("x")


def test_validate_embedding_dimension() -> None:
    service, _ = make()
    assert len(service.validate_embedding_dimension(vector(1.0))) == DIM
    with pytest.raises(EmbeddingDimensionError):
        service.validate_embedding_dimension([1.0])
    with pytest.raises(GeminiResponseValidationError):
        service.validate_embedding_dimension([float("nan")] * DIM)


def test_merged_or_missing_embeddings_are_detected() -> None:
    service, _ = make(fake.embeddings(vector(1.0)))
    with pytest.raises(GeminiResponseValidationError, match="Expected 2"):
        service.generate_embeddings(["a", "b"])


def test_zero_vector_is_rejected() -> None:
    service, _ = make(fake.embeddings(vector(0.0)))
    with pytest.raises(GeminiResponseValidationError, match="zero"):
        service.generate_embedding("x")


def test_retryable_errors_are_retried_and_permanent_failure_raised() -> None:
    service, client = make(fake.api_error(503), fake.embeddings(vector(1.0)))
    assert len(service.generate_embedding("x")) == DIM
    assert client.models.embed_content.call_count == 2
    failing, _ = make(*[fake.api_error(500)] * 4)
    with pytest.raises(GeminiServiceUnavailableError):
        failing.generate_embedding("x")
