"""Chunk and query embedding through the real service with a mocked API."""

from __future__ import annotations

import pytest

from app.core.exceptions import (
    EmbeddingDimensionError,
    GeminiAuthenticationError,
    GeminiQuotaExceededError,
    InvalidInputError,
)
from app.rag.schemas import Chunk
from tests.fixtures import ai_fakes
from tests.fixtures.rag_fakes import DIMENSION, embedded_texts, lexical_embeddings


def chunks(n: int) -> list[Chunk]:
    return [Chunk(i, f"unique text {i}", section_title="S") for i in range(n)]


def test_batches_and_titles_documents():
    manager, client = lexical_embeddings()
    embedded = manager.embed_chunks("Policy", chunks(150))
    assert len(embedded.vectors) == 150 and len(embedded.vectors[0]) == DIMENSION
    assert client.models.embed_content.call_count == 2  # 100 per request
    first = client.models.embed_content.call_args_list[0].kwargs["contents"][0]
    assert first.parts[0].text == "title: Policy - S | text: unique text 0"


def test_unchanged_chunks_are_not_embedded_again():
    manager, client = lexical_embeddings()
    first = manager.embed_chunks("Policy", chunks(3))
    existing = dict(zip(first.keys, first.vectors))
    second = manager.embed_chunks("Policy", chunks(4), existing)
    assert (second.generated, second.reused) == (1, 3)
    assert embedded_texts(client) == 4
    renamed = manager.embed_chunks("Other title", chunks(3), existing)
    assert renamed.reused == 0  # the title is part of the embedding input


def test_empty_text_is_rejected_before_calling_the_api():
    manager, client = lexical_embeddings()
    with pytest.raises(InvalidInputError):
        manager.embed_query("   ")
    client.models.embed_content.assert_not_called()


def test_wrong_dimension_is_rejected():
    manager, client = lexical_embeddings()
    client.models.embed_content.side_effect = lambda **_: ai_fakes.embeddings([0.1] * 3072)
    with pytest.raises(EmbeddingDimensionError):
        manager.embed_query("question")


def test_rate_limit_is_retried():
    manager, client = lexical_embeddings()
    client.models.embed_content.side_effect = [
        ai_fakes.api_error(429, "RESOURCE_EXHAUSTED", "per minute"),
        ai_fakes.embeddings([1.0] + [0.0] * (DIMENSION - 1)),
    ]
    assert manager.embed_query("question")[0] == 1.0
    assert client.models.embed_content.call_count == 2


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (ai_fakes.api_error(401, "UNAUTHENTICATED"), GeminiAuthenticationError),
        (ai_fakes.api_error(429, "RESOURCE_EXHAUSTED", "quota PerDay exceeded"), GeminiQuotaExceededError),
    ],
)
def test_permanent_errors_are_not_retried(error, expected):
    manager, client = lexical_embeddings()
    client.models.embed_content.side_effect = error
    with pytest.raises(expected):
        manager.embed_query("question")
    assert client.models.embed_content.call_count == 1
