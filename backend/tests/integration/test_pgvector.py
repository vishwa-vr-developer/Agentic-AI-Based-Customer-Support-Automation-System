"""pgvector availability, vector storage and similarity search (synthetic vectors only)."""

from __future__ import annotations

import math

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import DataError, StatementError
from sqlalchemy.orm import Session

from app.core.exceptions import EmbeddingDimensionError, InvalidSearchParameterError
from app.database.connection import get_embedding_column_dimension
from app.models import DocumentChunk, IngestionStatus
from app.models.document_chunk import EMBEDDING_DIMENSION
from app.services.vector_search import DistanceMetric, search_similar_documents
from tests.fixtures.helpers import add_chunk, basis, make_document, mix

SQRT_HALF = math.sqrt(0.5)


def test_extension_and_vector_type_available(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        assert conn.execute(text("SELECT extversion FROM pg_extension WHERE extname='vector'")).scalar()
        assert conn.execute(text("SELECT 1 FROM pg_type WHERE typname = 'vector'")).scalar() == 1


def test_vector_operators_work(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        cos = conn.execute(text("SELECT '[1,0,0]'::vector <=> '[1,1,0]'::vector")).scalar()
        l2 = conn.execute(text("SELECT '[0,0,0]'::vector <-> '[3,4,0]'::vector")).scalar()
        ip = conn.execute(text("SELECT '[1,2,3]'::vector <#> '[4,5,6]'::vector")).scalar()
    assert cos == pytest.approx(1 - SQRT_HALF)
    assert l2 == pytest.approx(5.0)
    assert ip == pytest.approx(-32.0)  # pgvector returns the NEGATIVE inner product


def test_application_role_does_not_need_superuser(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        is_super = conn.execute(text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")).scalar()
    assert is_super is False


def test_embedding_column_dimension_matches_configuration(migrated_engine: Engine) -> None:
    assert get_embedding_column_dimension(migrated_engine) == EMBEDDING_DIMENSION == 768


def test_vector_insert_and_read_back(db_session: Session) -> None:
    document = make_document(db_session)
    vector = mix({0: 3.0, 5: 4.0})
    chunk = add_chunk(db_session, document, 0, vector)
    db_session.expire_all()
    stored = db_session.get(DocumentChunk, chunk.id)
    assert len(stored.embedding) == EMBEDDING_DIMENSION
    assert stored.embedding[0] == pytest.approx(0.6, abs=1e-6)
    assert stored.embedding[5] == pytest.approx(0.8, abs=1e-6)


def test_wrong_dimension_is_rejected_by_the_database(db_session: Session) -> None:
    document = make_document(db_session)
    with pytest.raises((DataError, StatementError, ValueError)):
        with db_session.begin_nested():
            add_chunk(db_session, document, 0, [1.0, 2.0, 3.0])


def test_cosine_search_orders_and_scores_correctly(db_session: Session) -> None:
    document = make_document(db_session)
    add_chunk(db_session, document, 0, basis(0), "identical")
    add_chunk(db_session, document, 1, mix({0: 1, 1: 1}), "45 degrees")
    add_chunk(db_session, document, 2, basis(1), "orthogonal")
    add_chunk(db_session, document, 3, [-x for x in basis(0)], "opposite")

    hits = search_similar_documents(basis(0), top_k=10, similarity_threshold=-1.0, session=db_session)
    assert [h.chunk_content for h in hits] == ["identical", "45 degrees", "orthogonal", "opposite"]
    assert [h.similarity for h in hits] == pytest.approx([1.0, SQRT_HALF, 0.0, -1.0], abs=1e-6)
    assert hits[0].distance == pytest.approx(0.0, abs=1e-6)
    assert hits[0].document_id == document.id
    assert hits[0].document_name == document.document_name
    assert hits[0].original_filename == document.original_filename
    assert hits[0].metadata == {"page": 1}


def test_top_k_and_similarity_threshold(db_session: Session) -> None:
    document = make_document(db_session)
    for i, vec in enumerate([basis(0), mix({0: 1, 1: 1}), basis(1)]):
        add_chunk(db_session, document, i, vec)
    assert len(search_similar_documents(basis(0), top_k=1, session=db_session)) == 1
    relevant = search_similar_documents(basis(0), top_k=10, similarity_threshold=0.5, session=db_session)
    assert [h.chunk_index for h in relevant] == [0, 1]
    assert search_similar_documents(basis(7), top_k=10, similarity_threshold=0.9, session=db_session) == []


def test_other_distance_metrics(db_session: Session) -> None:
    document = make_document(db_session)
    add_chunk(db_session, document, 0, basis(0), "near")
    add_chunk(db_session, document, 1, basis(1), "far")
    l2 = search_similar_documents(basis(0), 2, -1.0, metric=DistanceMetric.L2, session=db_session)
    assert [h.chunk_content for h in l2] == ["near", "far"]
    assert l2[0].distance == pytest.approx(0.0, abs=1e-6)
    assert l2[1].distance == pytest.approx(math.sqrt(2), abs=1e-6)
    ip = search_similar_documents(basis(0), 2, -1.0, metric=DistanceMetric.INNER_PRODUCT, session=db_session)
    assert [h.similarity for h in ip] == pytest.approx([1.0, 0.0], abs=1e-6)


def test_only_completed_documents_are_searched(db_session: Session) -> None:
    done = make_document(db_session, status=IngestionStatus.COMPLETED)
    pending = make_document(db_session, status=IngestionStatus.PROCESSING)
    add_chunk(db_session, done, 0, basis(0), "done")
    add_chunk(db_session, pending, 0, basis(0), "pending")
    hits = search_similar_documents(basis(0), 10, session=db_session)
    assert [h.chunk_content for h in hits] == ["done"]
    everything = search_similar_documents(basis(0), 10, only_completed_documents=False, session=db_session)
    assert {h.chunk_content for h in everything} == {"done", "pending"}


def test_search_validates_inputs(db_session: Session) -> None:
    with pytest.raises(EmbeddingDimensionError):
        search_similar_documents([1.0, 2.0], session=db_session)
    with pytest.raises(InvalidSearchParameterError):
        search_similar_documents(basis(0), top_k=0, session=db_session)
    with pytest.raises(InvalidSearchParameterError):
        search_similar_documents(basis(0), top_k=10_000, session=db_session)
    with pytest.raises(InvalidSearchParameterError):
        search_similar_documents(basis(0), similarity_threshold=float("nan"), session=db_session)
    with pytest.raises(InvalidSearchParameterError):
        search_similar_documents([float("nan")] * EMBEDDING_DIMENSION, session=db_session)
    with pytest.raises(InvalidSearchParameterError):
        search_similar_documents([0.0] * EMBEDDING_DIMENSION, session=db_session)


def test_search_is_parameterised_not_string_built(db_session: Session) -> None:
    """A hostile string in the embedding is rejected as non-numeric, never executed as SQL."""
    with pytest.raises((ValueError, TypeError)):
        search_similar_documents(["1); DROP TABLE users;--"] * EMBEDDING_DIMENSION, session=db_session)  # type: ignore[list-item]
    assert db_session.scalar(select(text("1"))) == 1
